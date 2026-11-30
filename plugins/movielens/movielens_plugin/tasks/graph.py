"""Knowledge graph construction, graph tasks and session-owned artifacts."""

import json
import re

from agent.workflows import TaskField, WorkflowReply, WorkflowTask
from movielens_plugin.graph.service import GraphService, TASK_ALGORITHMS, markdown
from movielens_plugin.graph.store import GraphBuilder


class GraphTasks:
    def graph_registry(self, session, state=None):
        state = state if state is not None else dict(session.data.get('workflows', {})) if session else {}
        self.prepared.seed(state)
        identifier = state.get('graph_id')
        if not isinstance(identifier, str) or not re.fullmatch(r'[0-9a-f]{32}', identifier):
            raise ValueError('请先在当前对话构建并校验知识图谱')
        expected = {}
        governance_id = state.get('governance_id')
        if governance_id:
            job = self.governance_service.get(governance_id)
            if not job or job['status'] != 'completed':
                raise ValueError('本对话的清洗版本不可用')
            expected.update({key: job['report'][key] for key in ('data_version', 'T1', 'T2')})
        training_id = state.get('training_id')
        if training_id:
            path = self.analysis_output / training_id / 'registry.json'
            analysis = json.loads(path.read_text(encoding='utf-8'))
            expected['analysis_version'] = analysis['analysis_version']
        return self.prepared.registry(identifier, expected)

    def build_graph(self, session, state, text, request, emit):
        options = request.get('options') or {}
        if not isinstance(options, dict) or set(options) - {'iteration1_id', 'iteration2_id'}:
            raise ValueError('构建图谱参数无效')
        first = options.get('iteration1_id') or state.get('governance_id')
        second = options.get('iteration2_id') or state.get('training_id')
        if any(not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{32}', value) for value in (first, second)):
            raise ValueError('请提供已完成的迭代一和迭代二任务 ID，或先在本对话完成清洗和训练')
        report = GraphBuilder(self.governance_output / first, self.analysis_output / second,
                              self.graph_output).run(on_progress=lambda phase: emit({'type': 'progress', 'content': phase}))
        state['graph_id'] = report['task_id']
        state['governance_id'] = first
        state['training_id'] = second
        state['analysis_governance_id'] = first
        state.pop('graph_query_id', None)
        state.setdefault('graph_ids', []).append(report['task_id'])
        return WorkflowReply(self.graph_summary(report), report)

    @staticmethod
    def graph_summary(report):
        counts = report['counts']
        return (f"### 知识图谱校验通过\n\n图谱版本 `{report['graph_version']}`；"
                f"训练截止 `{report['input']['T1']}`。\n\n"
                f"用户 {counts['users']}、电影 {counts['movies']}、类型 {counts['genres']}；"
                f"实体 {counts['entities']}、关系 {counts['relations']}，训练评分 {counts['ratings']}。\n\n"
                "可打开右侧「图谱」浏览真实节点与关系，或选择推荐、电影社区和链接分析任务。\n\n"
                + '；'.join(report['limitations']))

    def followup_graph(self, session, state, text, request, emit):
        registry = self.graph_registry(session, state)
        return WorkflowReply(self.graph_summary(registry.report), registry.report)

    def graph_query(self, task):
        def run(session, state, text, request, emit):
            options = request.get('options') or {}
            if not isinstance(options, dict):
                raise ValueError('图任务参数必须是 JSON 对象')
            options = dict(options)
            if self.result_llm is not None:
                emit({'type': 'progress', 'content': 'LLM 理解图任务并生成受约束参数'})
                options = self.result_llm.graph_plan(task, text, options)
            elif task == 'recommendation' and 'user_id' not in options:
                match = re.search(r'(?:userid|用户)\s*[:：]?\s*(\d+)', text, re.I)
                if match:
                    options['user_id'] = int(match.group(1))
            algorithm = options.pop('algorithm', None)
            if algorithm is None:
                aliases = {'基于内容': 'content', 'item-item': 'item_item', '协同过滤': 'item_item',
                           'k-means': 'graph_kmeans', 'kmeans': 'graph_kmeans', '层次': 'agglomerative',
                           'pagerank': 'pagerank', '随机游走': 'random_walk'}
                selected = {value for alias, value in aliases.items()
                            if alias in text.lower() and value in TASK_ALGORITHMS[task]}
                if len(selected) == 1:
                    algorithm = selected.pop()
            registry = self.graph_registry(session, state)
            service = GraphService(registry)
            job = service.run(task, options, algorithm,
                              on_progress=lambda phase: emit({'type': 'progress', 'content': phase}))
            session.save_json_artifact(f"graph-{job['task_id']}.json", job)
            state['graph_query_id'] = job['task_id']
            state.setdefault('graph_queries', {})[job['task_id']] = registry.report['task_id']
            base = f"/api/workflows/{session.data['id']}"
            content = markdown(job) + f"\n\n[下载本次 JSON]({base}/graph-json/{job['task_id']}) · [下载报告]({base}/graph-report/{job['task_id']})"
            return WorkflowReply(content, self.graph_evidence(job))
        return run

    @staticmethod
    def graph_evidence(job):
        evidence = {**job, 'results': []}
        for result in job['results']:
            item = {key: value for key, value in result.items() if key not in {'assignments', 'subgraph'}}
            if 'communities' in item:
                item['communities'] = item['communities'][:12]
            for name in ('recommendations', 'ranking'):
                if name in item:
                    item[f'total_{name}'] = len(item[name])
                    item[name] = item[name][:20]
            evidence['results'].append(item)
        return evidence

    def graph_job(self, session, identifier):
        if not isinstance(identifier, str) or not re.fullmatch(r'[0-9a-f]{32}', identifier):
            raise ValueError('图查询 ID 无效')
        if identifier not in session.data.get('workflows', {}).get('graph_queries', {}):
            raise ValueError('本对话没有此图查询')
        path = session.artifacts_dir / f'graph-{identifier}.json'
        return json.loads(path.read_text(encoding='utf-8'))

    def followup_graph_query(self, session, state, text, request, emit):
        registry = self.graph_registry(session, state)
        job = self.graph_job(session, state.get('graph_query_id'))
        if job['graph_version'] != registry.report['graph_version']:
            raise ValueError('追问结果与当前知识图谱版本不一致，请重新运行图任务')
        return WorkflowReply(markdown(job), self.graph_evidence(job))

    def graph_json(self, session, identifier, variant):
        try:
            job = self.graph_job(session, identifier)
            return json.dumps(job, ensure_ascii=False, indent=2).encode(), 'application/json; charset=utf-8'
        except (ValueError, FileNotFoundError):
            return None

    def graph_report(self, session, identifier, variant):
        try:
            return markdown(self.graph_job(session, identifier)).encode(), 'text/markdown; charset=utf-8'
        except (ValueError, FileNotFoundError):
            return None

    def install_graph(self, workflows):
        self.register_task(workflows, 'graph-build', WorkflowTask(
            '构建知识图谱', '迭代三 · 校验前两轮版本，构建训练期实体与关系',
            '默认使用本对话清洗和训练结果；高级参数可填写 iteration1_id、iteration2_id。',
            self.build_graph, self.followup_graph, '图谱', advanced=True, result_llm=self.result_llm))
        workflows.register_artifact('graph-json', self.graph_json)
        workflows.register_artifact('graph-report', self.graph_report)
        definitions = (
            ('recommendation', '电影推荐', '基于内容与 Item-Item 协同过滤', (TaskField('user_id', '用户 ID', 'UserID', 'integer'),)),
            ('community', '电影社区', '节点相似度 K-Means 与凝聚式层次聚类', (TaskField('movie_id', '目标电影（可选）', 'MovieID，可留空', 'integer'),)),
            ('links', '链接分析', 'PageRank 与有限步随机游走', (TaskField('movie_id', '种子电影（可选）', 'MovieID，可留空', 'integer'),)))
        for name, label, description, fields in definitions:
            self.register_task(workflows, name, WorkflowTask(label, '迭代三 · ' + description,
                '先完成图谱校验；高级参数可指定 algorithm、top_k 和 parameters。',
                self.graph_query(name), self.followup_graph_query, label, fields=fields,
                advanced=True, result_llm=self.result_llm))
