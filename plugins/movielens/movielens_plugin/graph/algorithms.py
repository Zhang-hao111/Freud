"""Six reproducible algorithms that consume only validated graph facts."""

import math
import time
from collections import Counter, defaultdict

import numpy as np
from scipy import sparse
from sklearn.cluster import AgglomerativeClustering, KMeans
from sklearn.metrics import silhouette_score
from sklearn.neighbors import NearestNeighbors

from movielens_plugin.analysis.data import GENRES


class GraphAlgorithms:
    def __init__(self, registry):
        self.registry = registry
        self.movie_ids = sorted(registry.movies)
        self.user_ids = sorted(registry.users)
        self.movie_index = {identifier: index for index, identifier in enumerate(self.movie_ids)}
        self.user_index = {identifier: index for index, identifier in enumerate(self.user_ids)}
        self.genres = np.asarray([[float(genre in registry.movies[identifier]["properties"]["genres"])
                                  for genre in GENRES] for identifier in self.movie_ids])
        lengths = np.linalg.norm(self.genres, axis=1, keepdims=True)
        self.genre_vectors = np.divide(self.genres, lengths, out=np.zeros_like(self.genres), where=lengths > 0)
        self.history = defaultdict(dict)
        for relation in registry.ratings:
            user_id = int(relation["source_id"].split(":")[1])
            movie_id = int(relation["target_id"].split(":")[1])
            previous = self.history[user_id].get(movie_id)
            if previous is None or relation["properties"]["timestamp"] > previous["properties"]["timestamp"]:
                self.history[user_id][movie_id] = relation
        rows, columns, values = [], [], []
        for user_id, movies in self.history.items():
            for movie_id, relation in movies.items():
                rows.append(self.user_index[user_id])
                columns.append(self.movie_index[movie_id])
                values.append(float(relation["properties"]["rating"]))
        ratings = sparse.csr_matrix((values, (rows, columns)), shape=(len(self.user_ids), len(self.movie_ids)))
        norms = np.sqrt(np.asarray(ratings.power(2).sum(axis=0)).ravel())
        self.item_vectors = ratings @ sparse.diags(np.divide(1, norms, out=np.zeros_like(norms), where=norms > 0))
        self._projection = None
        self._population = None

    def population_prior(self):
        if self._population is None:
            counts = np.zeros(len(self.movie_ids))
            sums = np.zeros(len(self.movie_ids))
            for movies in self.history.values():
                for movie_id, relation in movies.items():
                    position = self.movie_index[movie_id]
                    counts[position] += 1
                    sums[position] += relation['properties']['rating']
            mean = float(sums.sum() / max(1, counts.sum()))
            scores = (sums + 20 * mean) / (counts + 20) / 5
            self._population = counts, scores
        return self._population

    def cold_start_recommendations(self, user_id, count, excluded, excluded_genres):
        counts, scores = self.population_prior()
        blocked = set(excluded) | set(self.history.get(user_id, {}))
        ranked = sorted((position for position, movie_id in enumerate(self.movie_ids)
                         if counts[position] > 0 and movie_id not in blocked
                         and not set(excluded_genres) & set(self.registry.movies[movie_id]['properties']['genres'])),
                        key=lambda position: (-scores[position], -counts[position], self.movie_ids[position]))[:count]
        return [{'rank': rank + 1, 'movie_id': self.movie_ids[position],
                 'title': self.registry.movies[self.movie_ids[position]]['properties']['title'],
                 'score': round(float(scores[position]), 8),
                 'evidence': {'source': 'training-population-prior', 'personalized': False,
                              'training_ratings': int(counts[position]), 'prior_weight': 20,
                              'explanation': '用户没有训练期高分历史，使用训练期全体评分的平滑均分作默认推荐；两种算法此时共用该后备策略。'}}
                for rank, position in enumerate(ranked)]

    def recommendations(self, algorithm, user_id, count=10, excluded=(), excluded_genres=(), neighbors=20):
        if user_id not in self.registry.users:
            raise ValueError("未知用户")
        history = self.history.get(user_id, {})
        positive = [(movie_id, relation) for movie_id, relation in history.items()
                    if relation["properties"]["rating"] >= 4]
        if not positive:
            return self.cold_start_recommendations(user_id, count, excluded, excluded_genres)
        positive.sort(key=lambda pair: (-pair[1]["properties"]["timestamp"], pair[0]))
        history_indices = [self.movie_index[identifier] for identifier, _ in positive]
        weights = np.asarray([relation["properties"]["rating"] for _, relation in positive], dtype=float)
        if algorithm == "content":
            preference = (self.genre_vectors[history_indices] * weights[:, None]).sum(axis=0)
            length = np.linalg.norm(preference)
            scores = self.genre_vectors @ (preference / length if length else preference)
            similarities = self.genre_vectors @ self.genre_vectors[history_indices].T
        elif algorithm == "item_item":
            similarities = (self.item_vectors.T @ self.item_vectors[:, history_indices]).toarray()
            if similarities.shape[1] > neighbors:
                indices = np.argpartition(similarities, -neighbors, axis=1)[:, -neighbors:]
                selected = np.zeros_like(similarities)
                np.put_along_axis(selected, indices, np.take_along_axis(similarities, indices, axis=1), axis=1)
            else:
                selected = similarities
            scores = selected @ weights / weights.sum()
            similarities = selected
        else:
            raise ValueError("未登记的推荐算法")
        blocked = set(excluded) | set(history)
        ranked = sorted((index for index, identifier in enumerate(self.movie_ids)
                         if identifier not in blocked and scores[index] > 0
                         and not set(excluded_genres) & set(self.registry.movies[identifier]["properties"]["genres"])),
                        key=lambda index: (-float(scores[index]), self.movie_ids[index]))[:count]
        result = []
        for index in ranked:
            movie_id = self.movie_ids[index]
            support = int(np.argmax(similarities[index] * weights))
            source_movie, rating = positive[support]
            shared = sorted(set(self.registry.movies[movie_id]["properties"]["genres"])
                            & set(self.registry.movies[source_movie]["properties"]["genres"]))
            evidence = {"history_relation": rating["id"], "history_movie_id": source_movie,
                        "history_rating": rating["properties"]["rating"],
                        "history_timestamp": rating["properties"]["timestamp"],
                        "similarity": round(float(similarities[index, support]), 8), "shared_genres": shared,
                        "source": "graph/rated + belongs_to" if algorithm == "content" else "graph/training-rating-cosine",
                        "path": [f"user:{user_id}", f"movie:{source_movie}",
                                 *([f"genre:{shared[0]}"] if shared and algorithm == "content" else []), f"movie:{movie_id}"]}
            if algorithm == "item_item":
                source_column = self.item_vectors[:, self.movie_index[source_movie]]
                target_column = self.item_vectors[:, index]
                evidence["common_raters"] = [self.user_ids[position] for position in
                                             source_column.multiply(target_column).nonzero()[0]][:5]
                evidence["path"] = [f"user:{user_id}", f"movie:{source_movie}",
                                    *([f"user:{evidence['common_raters'][0]}"] if evidence["common_raters"] else []),
                                    f"movie:{movie_id}"]
            result.append({"rank": len(result) + 1, "movie_id": movie_id,
                           "title": self.registry.movies[movie_id]["properties"]["title"],
                           "score": round(float(scores[index]), 8), "evidence": evidence})
        return result

    def projection(self):
        if self._projection is None:
            count = len(self.movie_ids)
            if count < 3:
                raise ValueError("图投影电影少于三个")
            neighbors = min(21, count)
            model = NearestNeighbors(n_neighbors=neighbors, metric="cosine", algorithm="brute")
            model.fit(self.genre_vectors)
            distances, indices = model.kneighbors(self.genre_vectors)
            rows, columns, values = [], [], []
            for source, (targets, gaps) in enumerate(zip(indices, distances)):
                for target, gap in zip(targets, gaps):
                    if source != target and 1 - gap > 1e-12:
                        rows.append(source)
                        columns.append(int(target))
                        values.append(float(1 - gap))
            directed = sparse.csr_matrix((values, (rows, columns)), shape=(count, count))
            self._projection = directed.maximum(directed.T)
            if self._projection.nnz == 0:
                raise ValueError("电影图投影没有有效连接")
        return self._projection

    def communities(self, algorithm, clusters=8):
        adjacency = self.projection()
        if not 2 <= clusters < len(self.movie_ids):
            raise ValueError("社区数必须至少为 2 且小于电影数")
        features = self.genre_vectors
        started = time.perf_counter()
        if algorithm == "graph_kmeans":
            labels = KMeans(n_clusters=clusters, n_init=20, random_state=20260930).fit_predict(features)
        elif algorithm == "agglomerative":
            labels = AgglomerativeClustering(n_clusters=clusters, linkage="average", metric="euclidean").fit_predict(features)
        else:
            raise ValueError("未登记的社区算法")
        degree = np.asarray(adjacency.sum(axis=1)).ravel()
        total_weight = float(degree.sum())
        modularity = 0.0
        cut = 0.0
        groups = []
        for label in sorted(set(labels.tolist())):
            positions = np.flatnonzero(labels == label)
            internal = float(adjacency[positions][:, positions].sum())
            volume = float(degree[positions].sum())
            modularity += internal / total_weight - (volume / total_weight) ** 2
            cut += volume - internal
            ordered = sorted(positions, key=lambda index: (-degree[index], self.movie_ids[index]))
            genre_counts = Counter(genre for index in positions
                                   for genre in self.registry.movies[self.movie_ids[index]]["properties"]["genres"])
            groups.append({"community": label, "size": len(positions), "genres": genre_counts.most_common(3),
                           "representatives": [{"movie_id": self.movie_ids[index],
                                                "title": self.registry.movies[self.movie_ids[index]]["properties"]["title"]}
                                               for index in ordered[:5]]})
        silhouette = None
        if 1 < len(set(labels.tolist())) < len(labels):
            silhouette = float(silhouette_score(features, labels, sample_size=min(2000, len(labels)), random_state=20260930))
        return {"assignments": {str(identifier): int(label) for identifier, label in zip(self.movie_ids, labels)},
                "communities": groups, "metrics": {"modularity": modularity,
                    "cut_weight_ratio": cut / total_weight, "silhouette": silhouette,
                    "nodes": len(labels), "edges": adjacency.nnz // 2, "communities": len(groups)},
                "runtime_seconds": time.perf_counter() - started}

    def links(self, algorithm, count=10, movie_id=None, user_id=None, topic=None, alpha=0.85,
              steps=30, tolerance=1e-10, max_iter=200):
        adjacency = self.projection()
        degree = np.asarray(adjacency.sum(axis=1)).ravel()
        count_nodes = len(self.movie_ids)
        initial = np.zeros(count_nodes)
        if sum(value is not None for value in (movie_id, user_id, topic)) > 1:
            raise ValueError("电影、用户或主题种子一次只能指定一种")
        if movie_id is not None:
            if movie_id not in self.movie_index:
                raise ValueError("目标电影不在训练期图谱中")
            initial[self.movie_index[movie_id]] = 1
        elif user_id is not None:
            if user_id not in self.registry.users:
                raise ValueError("未知用户")
            for identifier, rating in self.history.get(user_id, {}).items():
                if rating["properties"]["rating"] >= 4:
                    initial[self.movie_index[identifier]] = rating["properties"]["rating"]
            if initial.sum() == 0:
                counts, population = self.population_prior()
                initial = np.where(counts > 0, population, 0)
        elif topic is not None:
            if topic not in GENRES:
                raise ValueError("未知电影类型主题")
            initial = self.genres[:, GENRES.index(topic)].copy()
        else:
            initial[:] = 1
        if initial.sum() == 0 or not np.any(initial[degree > 0]):
            raise ValueError("种子没有有效训练期连接")
        initial /= initial.sum()
        transition = sparse.diags(np.divide(1, degree, out=np.zeros_like(degree), where=degree > 0)) @ adjacency
        scores = initial.copy()
        residual = 0.0
        iterations = 0
        started = time.perf_counter()
        limit = max_iter if algorithm == "pagerank" else steps
        for iterations in range(1, limit + 1):
            walked = transition.T @ scores + initial * scores[degree == 0].sum()
            updated = alpha * walked + (1 - alpha) * initial if algorithm == "pagerank" else 0.5 * (walked + scores)
            residual = float(np.abs(updated - scores).sum())
            scores = updated
            if algorithm == "pagerank" and residual < tolerance:
                break
        converged = residual < tolerance
        if algorithm == "pagerank" and not converged:
            raise ValueError(f"PageRank 在 {max_iter} 次迭代内未收敛，残差 {residual}")
        ranked = sorted(range(count_nodes), key=lambda index: (-scores[index], self.movie_ids[index]))[:count]
        return {"ranking": [{"rank": position + 1, "movie_id": self.movie_ids[index],
                             "title": self.registry.movies[self.movie_ids[index]]["properties"]["title"],
                             "score": float(scores[index]), "weighted_degree": float(degree[index])}
                            for position, index in enumerate(ranked)],
                "metrics": {"iterations": iterations, "l1_residual": residual, "converged": converged,
                            "score_sum": float(scores.sum()), "nodes": count_nodes,
                            "edges": adjacency.nnz // 2},
                "runtime_seconds": time.perf_counter() - started,
                "score_meaning": "PageRank 稳态访问概率" if algorithm == "pagerank" else "有限步惰性随机游走访问概率",
                "limitations": ["节点网络分数不是电影质量或用户喜好。",
                                "电影投影使用训练期电影类型的余弦相似度 top-20 对称邻接。"]}

    def evaluate_recommendations(self, algorithm, count=10, neighbors=20, max_users=100):
        stages = {}
        for stage, rows in self.registry.evaluation.items():
            relevant = defaultdict(set)
            for user_id, movie_id, rating, timestamp in rows:
                if rating >= 4 and movie_id not in self.history.get(user_id, {}):
                    relevant[user_id].add(movie_id)
            eligible = sorted(set(relevant) & set(self.history))[:max_users]
            precision, recall, ndcg = [], [], []
            covered, failures = 0, 0
            for user_id in eligible:
                try:
                    recommendations = self.recommendations(algorithm, user_id, count, neighbors=neighbors)
                except ValueError:
                    recommendations = []
                    failures += 1
                ranked = [item["movie_id"] for item in recommendations]
                hits = [int(identifier in relevant[user_id]) for identifier in ranked]
                precision.append(sum(hits) / count)
                recall.append(sum(hits) / len(relevant[user_id]))
                dcg = sum(hit / math.log2(position + 2) for position, hit in enumerate(hits))
                ideal = sum(1 / math.log2(position + 2) for position in range(min(count, len(relevant[user_id]))))
                ndcg.append(dcg / ideal if ideal else 0)
                covered += sum(identifier in self.movie_index for identifier in relevant[user_id])
            stages[stage] = {"evaluated_users": len(eligible), "eligible_users": len(set(relevant) & set(self.history)),
                             "sampling": f"按 UserID 排序前 {max_users} 个，非全量指标",
                             "precision_at_k": float(np.mean(precision)) if precision else None,
                             "recall_at_k": float(np.mean(recall)) if recall else None,
                             "ndcg_at_k": float(np.mean(ndcg)) if ndcg else None,
                             "candidate_coverage": covered / sum(len(relevant[user]) for user in eligible) if eligible else None,
                             "unpredictable_users": failures, "k": count}
        return stages
