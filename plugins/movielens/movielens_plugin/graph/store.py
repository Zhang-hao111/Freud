"""Build and validate training-only knowledge graphs with artifact provenance."""

import argparse
import hashlib
import json
import uuid
from array import array
from functools import cached_property
from pathlib import Path

from agent.session import _write_json
from movielens_plugin.analysis.data import IterationOneDataset, digest
from movielens_plugin.analysis.tools import AnalysisRegistry


GRAPH_SCHEMA = "ml1m-knowledge-graph-v2-all-entities"


def version_of(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def write_json(path, value):
    _write_json(Path(path), value)


class GraphBuilder:
    def __init__(self, iteration1_run, iteration2_run, output):
        self.dataset = IterationOneDataset(iteration1_run)
        self.analysis = AnalysisRegistry(iteration2_run)
        self.output = Path(output).resolve()

    def run(self, on_progress=None):
        notify = on_progress or (lambda phase: None)
        notify("校验前两轮数据版本与训练截止时间")
        dataset, analysis = self.dataset, self.analysis
        expected = dataset.report
        for name in ("data_version", "rule_version", "score_version", "cleaned_sha256", "T1", "T2"):
            if analysis.data["input"].get(name) != expected[name]:
                raise ValueError(f"迭代二与迭代一版本或时间边界不一致：{name}")
        manifest = {}
        for task in ("classification", "clustering", "reduction"):
            if len(analysis.data[task]["algorithms"]) != 2:
                raise ValueError(f"缺少迭代二 {task} 的两种算法产物")
            for algorithm, item in analysis.data[task]["algorithms"].items():
                if item.get("training_cutoff") != expected["T1"]:
                    raise ValueError(f"迭代二 {algorithm} 训练截止不一致")
                for name in ("model_path", "result_path"):
                    if name in item:
                        manifest[item[name]] = digest(analysis.path(item[name]))
        manifest["profiles.json"] = digest(analysis.path("profiles.json"))
        manifest["registry.json"] = digest(analysis.registry_path)
        profile_ids = set(analysis.profiles["user_ids"])
        if set(analysis.profiles['details']) != {str(identifier) for identifier in profile_ids}:
            raise ValueError('迭代二画像用户与画像详情不一致')
        training = dataset.splits["train"]
        active_users = {row.user_id for row in training}
        active_movies = {row.movie_id for row in training}
        if profile_ids != set(dataset.users):
            raise ValueError("迭代二画像未覆盖全部清洗用户，请重新训练全用户模型")
        input_data = {key: expected[key] for key in
                      ("data_version", "rule_version", "score_version", "cleaned_sha256", "T1", "T2")}
        input_data.update(analysis_version=analysis.data["analysis_version"],
                          analysis_artifacts=manifest, schema=GRAPH_SCHEMA)
        graph_version = version_of(input_data)
        provenance = {"data_version": expected["data_version"], "graph_version": graph_version,
                      "training_cutoff": expected["T1"]}
        entities, relations = [], []

        def entity(identifier, kind, properties, source):
            entities.append({"id": identifier, "kind": kind, "properties": properties,
                             "source": source, "derived": False, **provenance})

        def relation(identifier, source, target, kind, properties, file_source, derived=False):
            relations.append({"id": identifier, "source_id": source, "target_id": target,
                              "kind": kind, "properties": properties, "source": file_source,
                              "derived": derived, **provenance})

        notify("构建用户、电影、类型及训练期评分关系")
        for user_id in sorted(dataset.users):
            properties = {"user_id": user_id, **dataset.users[user_id], 'training_active': user_id in active_users}
            if user_id in profile_ids:
                properties["analysis"] = {"profile": analysis.profiles["details"][str(user_id)],
                                          "analysis_version": analysis.data["analysis_version"],
                                          "source": "iteration2/profiles.json", "derived": True}
            entity(f"user:{user_id}", "user", properties, "cleaned/users.dat")
        genres = set()
        for movie_id in sorted(dataset.movies):
            movie = dataset.movies[movie_id]
            entity(f"movie:{movie_id}", "movie", {"movie_id": movie_id, **movie,
                   'training_active': movie_id in active_movies}, "cleaned/movies.dat")
            for genre in movie["genres"]:
                genres.add(genre)
                relation(f"genre:{movie_id}:{genre}", f"movie:{movie_id}", f"genre:{genre}",
                         "belongs_to", {}, "cleaned/movies.dat")
        for genre in sorted(genres):
            entity(f"genre:{genre}", "genre", {"name": genre}, "cleaned/movies.dat")
        for row in training:
            relation(f"rating:{row.sequence}", f"user:{row.user_id}", f"movie:{row.movie_id}",
                     "rated", {"rating": row.rating, "timestamp": row.timestamp}, "cleaned/ratings.dat")
        notify("接入带版本的用户群体与降维产物")
        by_id = {item["id"]: item for item in entities}
        for task in ("clustering", "reduction"):
            for algorithm, item in analysis.data[task]["algorithms"].items():
                result = json.loads(analysis.path(item["result_path"]).read_text(encoding="utf-8"))
                if result.get("training_cutoff") != expected["T1"]:
                    raise ValueError(f"{algorithm} 结果截止时间不一致")
                values = result["assignments"] if task == "clustering" else result["coordinates"]
                if result.get('result_version') != item.get('result_version'):
                    raise ValueError(f'{algorithm} 结果版本与登记不一致')
                if set(values) != {str(identifier) for identifier in profile_ids}:
                    raise ValueError(f'{algorithm} 结果没有完整覆盖登记画像用户')
                for key, value in values.items():
                    node_id = f"user:{int(key)}"
                    if node_id not in by_id or int(key) not in profile_ids:
                        raise ValueError(f"{algorithm} 结果引用未知训练用户 {key}")
                    by_id[node_id]["properties"].setdefault("derived_results", {})[algorithm] = {
                        "value": value, "result_version": result["result_version"],
                        "source": "iteration2/" + item["result_path"], "derived": True,
                        "training_cutoff": expected["T1"], "analysis_version": analysis.data["analysis_version"]}
        validation = {"passed": True, "orphan_relations": 0, "post_training_ratings": 0,
                      "duplicate_entities": 0, "input_versions_match": True}
        ids = {item["id"] for item in entities}
        validation["duplicate_entities"] = len(entities) - len(ids)
        validation["orphan_relations"] = sum(item["source_id"] not in ids or item["target_id"] not in ids
                                             for item in relations)
        validation["post_training_ratings"] = sum(item["kind"] == "rated" and
                                                  item["properties"]["timestamp"] > dataset.t1 for item in relations)
        if any(validation[key] for key in ("duplicate_entities", "orphan_relations", "post_training_ratings")):
            raise ValueError("图谱校验失败")
        task_id = uuid.uuid4().hex
        run_dir = self.output / task_id
        run_dir.mkdir(parents=True)
        notify("保存图谱与验证测试期独立评价数据")
        graph_path = run_dir / "graph.json"
        write_json(graph_path, {"entities": entities, "relations": relations})
        holdout = {stage: [[row.user_id, row.movie_id, row.rating, row.timestamp]
                           for row in dataset.splits[stage]] for stage in ("validation", "test")}
        write_json(run_dir / "evaluation.json", holdout)
        report = {"status": "completed", "task_id": task_id, "graph_version": graph_version,
                  "schema": GRAPH_SCHEMA, "input": input_data, "validation": validation,
                  "counts": {"users": len(dataset.users), "movies": len(dataset.movies), "genres": len(genres),
                             "entities": len(entities), "relations": len(relations), "ratings": len(training)},
                  "coverage": {"users": {"included": len(dataset.users), "available": len(dataset.users),
                                         'training_active': len(active_users)},
                               "movies": {"included": len(dataset.movies), "available": len(dataset.movies),
                                          'training_active': len(active_movies)},
                               "profile_users": len(profile_ids)},
                  "files": {"graph.json": digest(graph_path), "evaluation.json": digest(run_dir / "evaluation.json")},
                  "limitations": ["自报人口属性未经真实性核验。", "包含全部清洗用户和电影；无训练评分的实体保留，明确标记为冷启动。",
                                  "验证和测试评分独立存储，仅用于评价，不参与图谱关系或投影。",
                                  "电影类型与用户属性为静态快照，缺少历史变更时间，按训练期可用快照假设使用。"]}
        write_json(run_dir / "registry.json", report)
        self.output.mkdir(parents=True, exist_ok=True)
        write_json(self.output / "latest.json", {"task_id": task_id, "graph_version": graph_version})
        notify("图谱校验完成")
        return report


class GraphRegistry:
    @cached_property
    def entity_positions(self):
        return {item['id']: index for index, item in enumerate(self.graph['entities'])}

    @cached_property
    def incident_relations(self):
        indices = {identifier: array('I') for identifier in self.entities}
        for index, relation in enumerate(self.graph['relations']):
            indices[relation['source_id']].append(index)
            if relation['target_id'] != relation['source_id']:
                indices[relation['target_id']].append(index)
        return indices

    def __init__(self, directory, expected=None):
        root = Path(directory).resolve()
        if not (root / "registry.json").is_file():
            latest = json.loads((root / "latest.json").read_text(encoding="utf-8"))
            candidate = (root / latest["task_id"]).resolve()
            if candidate.parent != root:
                raise ValueError("图谱路径越界")
            root = candidate
        self.run_dir = root
        self.report = json.loads((root / "registry.json").read_text(encoding="utf-8"))
        if self.report.get("status") != "completed" or not self.report.get("validation", {}).get("passed"):
            raise ValueError("知识图谱未构建完成或校验失败")
        if expected and any(self.report["input"].get(key) != value for key, value in expected.items()):
            raise ValueError("知识图谱与当前对话数据版本或时间边界不一致")
        if version_of(self.report["input"]) != self.report["graph_version"]:
            raise ValueError("知识图谱版本校验失败")
        if set(self.report.get('files', {})) != {'graph.json', 'evaluation.json'}:
            raise ValueError('知识图谱缺少完整文件校验信息')
        for name, expected_hash in self.report["files"].items():
            if name not in {"graph.json", "evaluation.json"} or digest(root / name) != expected_hash:
                raise ValueError(f"知识图谱文件校验失败：{name}")
        self.graph = json.loads((root / "graph.json").read_text(encoding="utf-8"))
        self.entities = {item["id"]: item for item in self.graph["entities"]}
        self.movies = {item["properties"]["movie_id"]: item for item in self.graph["entities"] if item["kind"] == "movie"}
        self.users = {item["properties"]["user_id"]: item for item in self.graph["entities"] if item["kind"] == "user"}
        self.ratings = [item for item in self.graph["relations"] if item["kind"] == "rated"]
        self.evaluation = json.loads((root / "evaluation.json").read_text(encoding="utf-8"))


def main():
    parser = argparse.ArgumentParser(description="构建并校验训练期 MovieLens 知识图谱")
    parser.add_argument("--iteration1-run", required=True)
    parser.add_argument("--iteration2-run", required=True)
    parser.add_argument("--output", default="graph-runs")
    args = parser.parse_args()
    report = GraphBuilder(args.iteration1_run, args.iteration2_run, args.output).run(on_progress=print)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
