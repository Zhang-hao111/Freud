import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from agent.session import SessionConflict, SessionStore
from agent.web import WebAgent, make_handler
from movielens_plugin import MovieLens, install_movie_lens
from movielens_plugin.analysis.training import AnalysisTrainer
from movielens_plugin.graph.algorithms import GraphAlgorithms
from movielens_plugin.graph.service import GraphService, tool_catalog
from movielens_plugin.graph.store import GraphBuilder, GraphRegistry
from movielens_plugin.resources import resource_reader
from movielens_plugin.task_llm import TaskLLM
from tests.test_analysis import create_iteration1_run


class GraphTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temporary.name)
        cls.first = create_iteration1_run(cls.root)
        cls.second = cls.root / 'analysis'
        report = AnalysisTrainer(cls.first, cls.second, clusters=3).run()
        cls.second_run = cls.second / report['task_id']
        cls.graph_dir = cls.root / 'graphs'
        cls.report = GraphBuilder(cls.first, cls.second_run, cls.graph_dir).run()
        cls.registry = GraphRegistry(cls.graph_dir)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def test_graph_contains_only_training_relations_with_provenance(self):
        report = self.registry.report
        self.assertEqual(report['counts']['ratings'], 48)
        self.assertTrue(report['validation']['passed'])
        self.assertEqual(len(self.registry.evaluation['test']), 16)
        for item in self.registry.graph['entities'] + self.registry.graph['relations']:
            self.assertEqual(item['graph_version'], report['graph_version'])
            self.assertEqual(item['training_cutoff'], '2000-01-06T23:59:59Z')
            self.assertIn('source', item)
        for item in self.registry.ratings:
            self.assertLessEqual(item['properties']['timestamp'], 947203199)
        self.assertIn('analysis', self.registry.users[1]['properties'])
        self.assertIn('pca', self.registry.users[1]['properties']['derived_results'])

    def test_mismatched_versions_and_corrupt_graph_are_rejected(self):
        with self.assertRaisesRegex(ValueError, '不一致'):
            GraphRegistry(self.graph_dir, {'T1': 'wrong'})
        registry_path = self.second_run / 'registry.json'
        original = registry_path.read_text(encoding='utf-8')
        try:
            content = json.loads(original)
            content['input']['T1'] = '2000-01-07T23:59:59Z'
            registry_path.write_text(json.dumps(content), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, '不一致'):
                GraphBuilder(self.first, self.second_run, self.graph_dir).run()
        finally:
            registry_path.write_text(original, encoding='utf-8')
        graph_path = self.registry.run_dir / 'graph.json'
        original_graph = graph_path.read_bytes()
        try:
            graph_path.write_bytes(original_graph + b' ')
            with self.assertRaisesRegex(ValueError, '文件校验失败'):
                GraphRegistry(self.graph_dir)
        finally:
            graph_path.write_bytes(original_graph)

    def test_all_six_tools_produce_versioned_actual_results(self):
        tools = tool_catalog(self.registry)
        self.assertEqual(len(tools), 6)
        for name in ('content', 'item_item'):
            result = tools[name].execute({'user_id': 2, 'top_k': 2})
            self.assertTrue(result.success, result.error)
            payload = json.loads(result.data)
            self.assertEqual(payload['graph_version'], self.report['graph_version'])
            seen = GraphAlgorithms(self.registry).history[2]
            for item in payload['recommendations']:
                self.assertNotIn(item['movie_id'], seen)
                self.assertTrue(item['evidence']['history_relation'].startswith('rating:'))
                self.assertTrue(item['evidence']['path'][0] == 'user:2')
            self.assertIn('test', payload['evaluation'])
        for name in ('graph_kmeans', 'agglomerative'):
            result = tools[name].execute({'parameters': {'clusters': 3}, 'movie_id': 10})
            self.assertTrue(result.success, result.error)
            payload = json.loads(result.data)
            self.assertEqual(payload['metrics']['nodes'], 8)
            self.assertEqual(len(payload['communities']), 3)
            self.assertEqual(payload['target_movie']['movie_id'], 10)
        for name in ('pagerank', 'random_walk'):
            result = tools[name].execute({'top_k': 3, 'topic': 'Drama'})
            self.assertTrue(result.success, result.error)
            payload = json.loads(result.data)
            self.assertEqual(len(payload['ranking']), 3)
            self.assertAlmostEqual(payload['metrics']['score_sum'], 1)

    def test_invalid_inputs_and_unknown_entities_do_not_return_placeholders(self):
        tools = tool_catalog(self.registry)
        for name, args in [('content', {'user_id': 999}), ('pagerank', {'movie_id': 999}),
                           ('random_walk', {'topic': 'unknown'}),
                           ('graph_kmeans', {'parameters': {'clusters': 100}}),
                           ('pagerank', {'parameters': {'alpha': 1}}),
                           ('item_item', {'user_id': 1, 'parameters': {'unknown': 2}})]:
            result = tools[name].execute(args)
            self.assertFalse(result.success, (name, result.data))

    def test_both_algorithm_results_are_saved_to_same_graph(self):
        service = GraphService(self.graph_dir)
        result = service.run('links', {'top_k': 3})
        self.assertEqual({item['algorithm'] for item in result['results']}, {'pagerank', 'random_walk'})
        saved = self.registry.run_dir / 'queries' / f"{result['task_id']}.json"
        self.assertTrue(saved.is_file())
        self.assertEqual(json.loads(saved.read_text(encoding='utf-8'))['graph_version'], self.report['graph_version'])

    def test_read_only_files_pagination_and_path_rejection(self):
        reader = resource_reader(SimpleNamespace(source=self.first / 'cleaned'))
        files = reader({'action': 'files'}, None)['files']
        self.assertEqual({item['name'] for item in files}, {'ratings.dat', 'users.dat', 'movies.dat'})
        preview = reader({'action': 'preview', 'name': 'users.dat'}, None)
        self.assertEqual(len(preview['lines']), 8)
        self.assertTrue(preview['eof'])
        with self.assertRaisesRegex(ValueError, '白名单'):
            reader({'action': 'preview', 'name': '../../config.json'}, None)
        with self.assertRaises(ValueError):
            reader({'action': 'preview', 'name': 'users.dat', 'offset': '-1'}, None)

    def test_workflows_build_query_followup_and_graph_resource(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = SessionStore(root / 'sessions')
            app = WebAgent({'workspace': str(root), 'traces_dir': str(root / 'traces'), 'shell_timeout': 1}, store)
            app.runtime.mount(install_movie_lens, source=self.first / 'cleaned',
                              governance_output=self.first.parent, analysis_output=self.second)
            workflows = app.conversations.workflows
            session = store.new(workspace=str(root))
            movie_lens = MovieLens(root, source=self.first / 'cleaned')
            movie_lens.governance_output = self.first.parent
            movie_lens.analysis_output = self.second
            movie_lens.graph_output = self.graph_dir
            session.data['workflows'] = {'graph_id': self.report['task_id']}
            state = session.data['workflows']
            reply = movie_lens.graph_query('links')(session, state, '链接分析', {'options': {'top_k': 3}}, lambda event: None)
            self.assertIn('PageRank', reply.content)
            session.save()
            self.assertIsNotNone(movie_lens.graph_json(session, state['graph_query_id'], None))
            self.assertIn('graph-build', workflows.plugins)
            response = resource_reader(movie_lens)({'action': 'graph', 'node': 'user:1'}, session)
            self.assertEqual(response['status'], 'completed')
            self.assertTrue(any(item['id'] == 'user:1' for item in response['nodes']))
            self.assertEqual(resource_reader(movie_lens)({'action': 'status'}, None)['status'], 'unavailable')

    def test_windows_compatible_session_lock_excludes_overlapping_turn(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = SessionStore(Path(temporary) / 'sessions')
            session = store.new(workspace=temporary)
            with session.turn():
                self.assertTrue(store.has_active_turn(session.data['id']))
                with self.assertRaises(SessionConflict):
                    with store.get(session.data['id']).turn():
                        self.fail('overlapping turn acquired the same session')
            self.assertFalse(store.has_active_turn(session.data['id']))

    def test_registered_resource_route_returns_raw_preview_and_rejects_other_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            app = WebAgent({'workspace': str(root), 'traces_dir': str(root / 'traces')}, SessionStore(root / 'sessions'))
            app.runtime.mount(install_movie_lens, source=self.first / 'cleaned')
            handler = make_handler(app).__new__(make_handler(app))
            handler.allowed = lambda: True
            responses = []
            handler.reply = lambda status, payload: responses.append((status, payload))
            handler.path = '/api/resources/movielens?action=preview&name=movies.dat'
            handler.do_GET()
            self.assertEqual(responses[-1][0], 200)
            self.assertTrue(responses[-1][1]['lines'][0].startswith('10::'))
            handler.path = '/api/resources/movielens?action=preview&name=..%2Fconfig.json'
            handler.do_GET()
            self.assertEqual(responses[-1][0], 400)

    def test_build_query_llm_followup_and_download_through_normal_workflows(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first_id, second_id = 'a' * 32, 'b' * 32
            shutil.copytree(self.first, root / 'governance-runs' / first_id)
            shutil.copytree(self.second_run, root / 'analysis-runs' / second_id)
            store = SessionStore(root / 'sessions')
            app = WebAgent({'workspace': str(root), 'traces_dir': str(root / 'traces')}, store)
            with patch.dict('os.environ', {'MOVIELENS_ROOT': str(root)}):
                app.runtime.mount(install_movie_lens, source=self.first / 'cleaned')
            session = store.new(workspace=str(root))
            events = []
            app.conversations.run_workflow(session, '构建知识图谱', {
                'mode': 'graph-build', 'options': {'iteration1_id': first_id, 'iteration2_id': second_id}}, events.append)
            self.assertEqual(events[-1]['type'], 'assistant', events)
            session = store.get(session.data['id'])
            self.assertEqual(session.data['workflows']['training_id'], second_id)
            reader = app.conversations.workflows
            self.assertEqual(reader.resource('movielens', {'action': 'status'}, session)['status'], 'completed')
            for task, options in [('recommendation', {'user_id': 2, 'top_k': 2}),
                                  ('community', {'parameters': {'clusters': 3}}), ('links', {'top_k': 3})]:
                events = []
                app.conversations.run_workflow(session, task, {'mode': task, 'options': options}, events.append)
                self.assertEqual(events[-1]['type'], 'assistant', events)
                session = store.get(session.data['id'])
                query_id = session.data['workflows']['graph_query_id']
                content, mime = reader.artifact(session, 'graph-json', query_id)
                self.assertEqual(len(json.loads(content)['results']), 2)
                self.assertTrue(mime.startswith('application/json'))
                self.assertIsNone(reader.artifact(store.new(workspace=str(root)), 'graph-json', query_id))
                self.assertEqual(reader.resource('movielens', {'action': 'graph'}, session)['status'], 'completed')
            provider = Mock()
            provider.complete_text.return_value = '节点分数根据训练期电影投影计算。'
            from dataclasses import replace
            reader.plugins['links'] = replace(reader.plugins['links'], result_llm=TaskLLM(provider))
            events = []
            app.conversations.run_workflow(session, '分数代表什么？', {'mode': 'followup', 'target': 'links'}, events.append)
            self.assertIn('LLM 解读', events[-1]['content'])
            payload = json.loads(provider.complete_text.call_args.args[0][-1].content)
            self.assertEqual(payload['evidence']['graph_version'], self.report['graph_version'])

    def test_llm_plan_honors_explicit_fields_and_invalid_json_fails(self):
        provider = Mock()
        provider.complete_text.return_value = '```json\n{"user_id":99,"top_k":5}\n```'
        self.assertEqual(TaskLLM(provider).graph_plan('recommendation', '推荐五部', {'user_id': 2}),
                         {'user_id': 2, 'top_k': 5})
        provider.complete_text.return_value = '无法输出结构'
        with self.assertRaises(ValueError):
            TaskLLM(provider).graph_plan('recommendation', '推荐', {})


if __name__ == '__main__':
    unittest.main()
