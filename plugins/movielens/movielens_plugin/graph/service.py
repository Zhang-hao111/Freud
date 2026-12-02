"""Versioned graph task tools, result registration and evidence rendering."""

import json
import math
import time
import uuid

from agent.types import BaseTool, ToolResult
from movielens_plugin.analysis.data import GENRES
from movielens_plugin.graph.algorithms import GraphAlgorithms
from movielens_plugin.graph.store import GraphRegistry, version_of, write_json


TASK_ALGORITHMS = {"recommendation": ("content", "item_item"),
                   "community": ("graph_kmeans", "agglomerative"),
                   "links": ("pagerank", "random_walk")}
LABELS = {"content": "基于内容推荐", "item_item": "Item-Item 协同过滤",
          "graph_kmeans": "节点相似度 K-Means", "agglomerative": "凝聚式层次聚类",
          "pagerank": "PageRank", "random_walk": "惰性随机游走"}


def positive_int(value, name, maximum=9007199254740991):
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
        raise ValueError(f"{name} 必须是 1 到 {maximum} 的整数")
    return value


class GraphTool(BaseTool):
    parameters = {"type": "object", "properties": {"user_id": {"type": "integer"},
                  "movie_id": {"type": "integer"}, "top_k": {"type": "integer"},
                  "topic": {"type": "string"}, "parameters": {"type": "object"},
                  "exclude_movie_ids": {"type": "array", "items": {"type": "integer"}},
                  "exclude_genres": {"type": "array", "items": {"type": "string"}},
                  "community_id": {"type": "integer"}}, "additionalProperties": False}
    algorithm = ""
    task = ""

    def __init__(self, registry, algorithms=None):
        self.registry = registry
        self.algorithms = algorithms or GraphAlgorithms(registry)

    def execute(self, args):
        try:
            payload = self.run(args)
            return ToolResult(True, data=json.dumps(payload, ensure_ascii=False))
        except (ValueError, TypeError, KeyError, FileNotFoundError) as error:
            return ToolResult(False, error=str(error))

    def run(self, args):
        common = {"user_id", "movie_id", "top_k", "topic", "parameters", "exclude_movie_ids", "exclude_genres", "community_id"}
        if not isinstance(args, dict) or set(args) - common:
            raise ValueError("图任务包含未登记输入项")
        count = positive_int(args.get("top_k", 10), "top_k", 100)
        parameters = args.get("parameters", {})
        if not isinstance(parameters, dict):
            raise ValueError("parameters 必须是 JSON 对象")
        started = time.perf_counter()
        result = {"algorithm": self.algorithm, "task": self.task,
                  "graph_version": self.registry.report["graph_version"],
                  "training_cutoff": self.registry.report["input"]["T1"],
                  "T2": self.registry.report["input"]["T2"],
                  "data_version": self.registry.report["input"]["data_version"],
                  "analysis_version": self.registry.report["input"]["analysis_version"]}
        if self.task == "recommendation":
            if set(args) - {"user_id", "top_k", "parameters", "exclude_movie_ids", "exclude_genres"}:
                raise ValueError("推荐不接受电影、主题或社区目标")
            allowed = {"neighbors"} if self.algorithm == "item_item" else set()
            if set(parameters) - allowed:
                raise ValueError("推荐参数未登记")
            user_id = positive_int(args.get("user_id"), "UserID")
            neighbors = positive_int(parameters.get("neighbors", 20), "neighbors", 200)
            excluded = args.get("exclude_movie_ids", [])
            excluded_genres = args.get("exclude_genres", [])
            if not isinstance(excluded, list) or any(not isinstance(value, int) or value < 1 for value in excluded):
                raise ValueError("排除电影必须是正整数列表")
            if not isinstance(excluded_genres, list) or any(value not in GENRES for value in excluded_genres):
                raise ValueError("排除类型包含未知名称")
            recommendations = self.algorithms.recommendations(self.algorithm, user_id, count, excluded,
                                                               excluded_genres, neighbors)
            if not recommendations:
                raise ValueError("排除条件下没有有效候选电影")
            result.update(recommendations=recommendations, user_id=user_id,
                          cold_start=not recommendations[0]['evidence'].get('personalized', True),
                          parameters={**({"neighbors": neighbors} if self.algorithm == "item_item" else {}),
                                      "top_k": count, "exclude_movie_ids": excluded,
                                      "exclude_genres": excluded_genres},
                          candidate_status="completed" if len(recommendations) == count else "insufficient_candidates",
                          limitations=["推荐分数不等于用户实际评分，也不构成喜好保证。",
                                       "所有训练期已评分电影均已排除；无高分历史用户使用明确标注的全体先验后备推荐，不代表个性化。",
                                       "评价只读取独立保存的验证/测试标签，不回写图谱。"])
            evaluation_path = self.registry.run_dir / f"evaluation-{self.algorithm}-{neighbors}-{count}.json"
            if evaluation_path.is_file():
                result["evaluation"] = json.loads(evaluation_path.read_text(encoding="utf-8"))
            else:
                result["evaluation"] = self.algorithms.evaluate_recommendations(self.algorithm, count, neighbors)
                write_json(evaluation_path, result["evaluation"])
            result["evaluation_scope"] = "默认无排除条件策略，固定参数、未以测试集选型；仅前100位符合条件的用户"
        elif self.task == "community":
            if set(args) - {"movie_id", "community_id", "top_k", "parameters"} or set(parameters) - {"clusters"}:
                raise ValueError("社区仅接受电影/社区目标和 clusters 参数")
            clusters = positive_int(parameters.get("clusters", 8), "clusters", 100)
            payload = self.algorithms.communities(self.algorithm, clusters)
            if "movie_id" in args:
                movie_id = positive_int(args["movie_id"], "MovieID")
                if str(movie_id) not in payload["assignments"]:
                    raise ValueError("目标电影不在训练期图谱中")
                result["target_movie"] = {"movie_id": movie_id, "community": payload["assignments"][str(movie_id)]}
            if "community_id" in args:
                community_id = args["community_id"]
                if not isinstance(community_id, int) or community_id not in {item["community"] for item in payload["communities"]}:
                    raise ValueError("目标社区不存在")
                payload["communities"] = [item for item in payload["communities"] if item["community"] == community_id]
            sample_ids = []
            for group in payload["communities"]:
                sample_ids.extend(item["movie_id"] for item in group["representatives"][:3])
            positions = [self.algorithms.movie_index[value] for value in sample_ids[:30]]
            adjacency = self.algorithms.projection()
            edges = [{"source": self.algorithms.movie_ids[source], "target": self.algorithms.movie_ids[target],
                      "weight": float(adjacency[source, target])}
                     for source in positions for target in positions if source < target and adjacency[source, target] > 0]
            result.update(payload, parameters={"clusters": clusters},
                          subgraph={"movie_ids": sample_ids[:30], "edges": edges},
                          limitations=["社区是训练期类型相似结构的统计划分，不是电影质量标签。",
                                       "两种算法使用同一电影投影，节点特征为类型余弦嵌入；群体编号不可直接跨算法比较。"])
        else:
            if set(args) - {"user_id", "movie_id", "topic", "top_k", "parameters"}:
                raise ValueError("链接分析包含不支持的输入")
            allowed = {"alpha", "tolerance", "max_iter"} if self.algorithm == "pagerank" else {"steps"}
            if set(parameters) - allowed:
                raise ValueError("链接分析包含未登记参数")
            alpha = parameters.get("alpha", 0.85)
            tolerance = parameters.get("tolerance", 1e-10)
            if not isinstance(alpha, (float, int)) or not math.isfinite(alpha) or not 0 < alpha < 1:
                raise ValueError("alpha 必须在 (0,1)")
            if not isinstance(tolerance, (float, int)) or not math.isfinite(tolerance) or not 0 < tolerance < 1:
                raise ValueError("tolerance 必须在 (0,1)")
            steps = positive_int(parameters.get("steps", 30), "steps", 1000)
            max_iter = positive_int(parameters.get("max_iter", 200), "max_iter", 2000)
            for key in ("movie_id", "user_id"):
                if key in args:
                    positive_int(args[key], key)
            result.update(self.algorithms.links(self.algorithm, count, args.get("movie_id"), args.get("user_id"),
                                               args.get("topic"), alpha, steps, tolerance, max_iter),
                          parameters={**({"alpha": alpha, "tolerance": tolerance, "max_iter": max_iter}
                                        if self.algorithm == "pagerank" else {"steps": steps, "lazy_probability": 0.5}),
                                      "top_k": count},
                          seed={key: args[key] for key in ("movie_id", "user_id", "topic") if key in args})
            if 'user_id' in args:
                history = self.algorithms.history.get(args['user_id'], {})
                result['cold_start'] = not any(item['properties']['rating'] >= 4 for item in history.values())
                if result['cold_start']:
                    result['limitations'].append('用户没有训练期高分历史，种子使用训练期全体评分先验，不是个性化偏好。')
        result["runtime_seconds"] = round(time.perf_counter() - started, 6)
        result["resource_usage"] = {"runtime_seconds": result["runtime_seconds"],
                                    "scope": "算法、证据与评价耗时；未测量全进程峰值内存"}
        result["result_version"] = version_of({"graph": result["graph_version"], "algorithm": self.algorithm, "args": args})
        return result


class ContentTool(GraphTool):
    name, task, algorithm = "recommend_content", "recommendation", "content"
    description = "基于训练图谱类型偏好推荐，附用户评分和电影类型路径证据"


class ItemItemTool(GraphTool):
    name, task, algorithm = "recommend_item_item", "recommendation", "item_item"
    description = "基于训练评分余弦相似度进行 Item-Item 协同过滤"


class CommunityKMeansTool(GraphTool):
    name, task, algorithm = "community_kmeans", "community", "graph_kmeans"
    description = "在同一训练电影图投影上按节点类型相似性运行 K-Means"


class AgglomerativeTool(GraphTool):
    name, task, algorithm = "community_agglomerative", "community", "agglomerative"
    description = "在同一训练电影图投影上运行凝聚式层次社区发现"


class PageRankTool(GraphTool):
    name, task, algorithm = "link_pagerank", "links", "pagerank"
    description = "在训练电影图投影上计算 PageRank 或带用户/主题种子的个性化 PageRank"


class RandomWalkTool(GraphTool):
    name, task, algorithm = "link_random_walk", "links", "random_walk"
    description = "在训练电影图投影上计算有限步惰性随机游走访问概率"


def tool_catalog(registry):
    algorithms = GraphAlgorithms(registry)
    return {tool.algorithm: tool(registry, algorithms) for tool in
            (ContentTool, ItemItemTool, CommunityKMeansTool, AgglomerativeTool, PageRankTool, RandomWalkTool)}


class GraphService:
    def __init__(self, directory, expected=None):
        self.registry = directory if isinstance(directory, GraphRegistry) else GraphRegistry(directory, expected)

    def run(self, task, arguments, algorithm=None, on_progress=None):
        if task not in TASK_ALGORITHMS:
            raise ValueError("未知图任务")
        algorithms = [algorithm] if algorithm else list(TASK_ALGORITHMS[task])
        if any(name not in TASK_ALGORITHMS[task] for name in algorithms):
            raise ValueError("未登记的图算法")
        tools = tool_catalog(self.registry)
        results = []
        for name in algorithms:
            if on_progress:
                on_progress(f"运行 {LABELS[name]}")
            result = tools[name].execute(arguments)
            if not result.success:
                raise ValueError(result.error)
            results.append(json.loads(result.data))
        task_id = uuid.uuid4().hex
        payload = {"status": "completed", "task_id": task_id, "task": task, "results": results,
                   "graph_version": self.registry.report["graph_version"],
                   "graph_task_id": self.registry.report["task_id"], "input": arguments}
        destination = self.registry.run_dir / "queries"
        destination.mkdir(exist_ok=True)
        write_json(destination / f"{task_id}.json", payload)
        return payload


def markdown(job):
    lines = ["### " + {"recommendation": "电影推荐", "community": "电影社区", "links": "链接分析"}[job["task"]],
             "", f"图谱版本 `{job['graph_version']}`；仅训练期关系参与计算。"]
    for result in job["results"]:
        lines += ["", "#### " + LABELS[result["algorithm"]], "",
                  f"实际参数 `{json.dumps(result['parameters'], ensure_ascii=False)}`；耗时 {result['runtime_seconds']:.4f} 秒。"]
        if "recommendations" in result:
            lines += ["", "| 排名 | 电影 | 分数 | 依据 |", "| --- | --- | --- | --- |"]
            paths = []
            for item in result["recommendations"]:
                evidence = item["evidence"]
                title = item["title"].replace("|", " / ")
                if evidence.get('personalized') is False:
                    lines.append(f"| {item['rank']} | {title}（{item['movie_id']}） | {item['score']:.6f} | 非个性化后备：训练评分 {evidence['training_ratings']} 条，先验权重 {evidence['prior_weight']} |")
                    continue
                lines.append(f"| {item['rank']} | {title}（{item['movie_id']}） | {item['score']:.6f} | 历史电影 {evidence['history_movie_id']}，评分 {evidence['history_rating']}，关系 {evidence['history_relation']} |")
                paths += [f"\n推荐 {item['movie_id']} 的图谱路径：`{' → '.join(evidence['path'])}`；"
                          f"共享类型 {', '.join(evidence['shared_genres']) or '无（按共同评分关联）'}，相似度 {evidence['similarity']:.6f}。\n"]
            lines += paths
            if result.get('cold_start'):
                lines += ['', '**历史不足：本次为训练期全体先验后备推荐，两种算法使用同一默认策略，没有伪造个人评分路径。**']
            lines += ["", f"候选状态：{result['candidate_status']}。", "", "评价（独立留出标签）：", "```json",
                      json.dumps(result["evaluation"], ensure_ascii=False, indent=2), "```"]
        elif "communities" in result:
            lines += ["", "| 社区 | 电影数 | 类型摘要 | 代表电影 |", "| --- | --- | --- | --- |"]
            for group in result["communities"]:
                titles = "、".join(item["title"].replace("|", " / ") for item in group["representatives"])
                lines.append(f"| {group['community']} | {group['size']} | {', '.join(name for name, _ in group['genres'])} | {titles} |")
            if "target_movie" in result:
                lines += ["", f"目标电影归属：`{json.dumps(result['target_movie'])}`"]
            lines += ["", "结构指标：", "```json", json.dumps(result["metrics"], ensure_ascii=False, indent=2), "```"]
        else:
            lines += ["", result["score_meaning"], "", "| 排名 | 电影 | 网络分数 |", "| --- | --- | --- |"]
            for item in result["ranking"]:
                title = item["title"].replace("|", " / ")
                lines.append(f"| {item['rank']} | {title}（{item['movie_id']}） | {item['score']:.8f} |")
            lines += ["", "算法诊断：", "```json", json.dumps(result["metrics"], ensure_ascii=False, indent=2), "```"]
        lines += ["", "局限：" + "；".join(result["limitations"])]
    return "\n".join(lines)
