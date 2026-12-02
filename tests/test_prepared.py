import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from agent.workflows import Workflows
from movielens_plugin import MovieLens
from movielens_plugin.analysis.training import AnalysisTrainer
from movielens_plugin.governance.pipeline import digest
from movielens_plugin.graph.store import GraphBuilder
from movielens_plugin.resources import resource_reader
from movielens_plugin.task_llm import TaskLLM
from tests.test_analysis import create_iteration1_run


class PreparedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temporary.name)
        cls.first_id = 'a' * 32
        first = cls.root / 'governance-runs' / cls.first_id
        first.parent.mkdir()
        create_iteration1_run(cls.root).rename(first)
        source = cls.root / 'ml-1m' / 'ml-1m'
        shutil.copytree(first / 'cleaned', source)
        report = json.loads((first / 'report.json').read_text())
        report['task_id'] = cls.first_id
        report['source_sha256'] = {table: digest(source / (table + '.dat')) for table in ('users', 'movies', 'ratings')}
        (first / 'report.json').write_text(json.dumps(report), encoding='utf-8')
        second = AnalysisTrainer(first, cls.root / 'analysis-runs').run()
        third = GraphBuilder(first, cls.root / 'analysis-runs' / second['task_id'], cls.root / 'graph-runs').run()
        cls.manifest = {'governance_id': cls.first_id, 'training_id': second['task_id'],
                        'graph_id': third['task_id'], 'user_id': 2, 'movie_id': 10}
        (cls.root / 'prepared.json').write_text(json.dumps(cls.manifest), encoding='utf-8')

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def setUp(self):
        self.movie_lens = MovieLens(self.root)

    def test_new_conversation_is_ready_without_writing_session_on_read(self):
        session = SimpleNamespace(data={'workflows': {}})
        result = resource_reader(self.movie_lens)({'action': 'graph'}, session)
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(session.data['workflows'], {})
        self.assertEqual(resource_reader(self.movie_lens)({'action': 'status'}, None)['status'], 'completed')

    def test_every_task_has_executable_defaults_and_analysis_examples(self):
        flows = Workflows()
        for install in (self.movie_lens.install_governance, self.movie_lens.install_training,
                        self.movie_lens.install_analysis, self.movie_lens.install_graph):
            install(flows)
        catalog = {task['id']: task for task in flows.catalog()}
        self.assertEqual(len(catalog), 7)
        self.assertTrue(all(task['defaults']['prompt'] for task in catalog.values()))
        self.assertEqual(catalog['training']['defaults']['values']['iteration1_id'], self.first_id)
        self.assertEqual(catalog['recommendation']['defaults']['values']['user_id'], '2')
        self.assertEqual(len(catalog['analysis']['defaults']['examples']), 3)
        state = {'governance_id': 'b' * 32, 'training_id': 'c' * 32}
        session = SimpleNamespace(data={'workflows': state})
        self.assertEqual(self.movie_lens.prepared.defaults('graph-build', session)['options'],
                         {'iteration1_id': 'b' * 32, 'iteration2_id': 'c' * 32})
        self.assertNotIn('graph_id', state)

    def test_changed_source_disables_prepared_prerequisites(self):
        self.assertTrue(self.movie_lens.prepared.manifest())
        source = self.movie_lens.source / 'users.dat'
        original = source.read_bytes()
        try:
            source.write_bytes(original + b'9::M::25::1::00000\n')
            self.assertEqual(self.movie_lens.prepared.manifest(), {})
            self.assertEqual(resource_reader(self.movie_lens)({'action': 'status'}, None)['status'], 'unavailable')
        finally:
            source.write_bytes(original)

    def test_cached_graph_is_revalidated_after_file_changes(self):
        self.movie_lens.graph_registry(None)
        path = self.root / 'graph-runs' / self.manifest['graph_id'] / 'graph.json'
        original = path.read_bytes()
        try:
            path.write_bytes(original + b' ')
            with self.assertRaisesRegex(ValueError, '文件校验失败'):
                self.movie_lens.graph_registry(None)
        finally:
            path.write_bytes(original)

    def test_legacy_session_reuses_full_population_only_for_same_cleaned_version(self):
        identifier = 'd' * 32
        directory = self.root / 'analysis-runs' / identifier
        directory.mkdir(exist_ok=True)
        original = json.loads((self.root / 'analysis-runs' / self.manifest['training_id'] / 'registry.json').read_text())
        original['profiles']['version'] = 'ml1m-user-profiles-v2'
        path = directory / 'registry.json'
        path.write_text(json.dumps(original), encoding='utf-8')
        state = {'training_id': identifier, 'training_ids': [identifier], 'governance_id': self.first_id,
                 'graph_query_id': 'old-query', 'graph_queries': {'old-query': 'old-graph'}}
        self.assertTrue(self.movie_lens.prepared.seed(state))
        self.assertEqual(state['training_id'], self.manifest['training_id'])
        self.assertIn(identifier, state['training_ids'])
        self.assertNotIn('graph_query_id', state)
        self.assertEqual(state['graph_queries']['old-query'], 'old-graph')
        original['input']['data_version'] = 'different-version'
        path.write_text(json.dumps(original), encoding='utf-8')
        state = {'training_id': identifier}
        self.assertFalse(self.movie_lens.prepared.seed(state))
        self.assertEqual(state['training_id'], identifier)

    def test_llm_plans_all_non_graph_query_tasks_with_form_priority(self):
        provider = Mock()
        llm = TaskLLM(provider)
        for task in ('governance', 'training', 'analysis', 'graph-build'):
            provider.complete_text.return_value = json.dumps({'summary': '执行本地分析', 'task': 'classification', 'options': {}})
            prompt, request, summary = llm.workflow_plan(task, '用户的需求', {'options': {'movie_id': 10}})
            self.assertEqual(request['options']['movie_id'], 10)
            self.assertEqual(summary, '执行本地分析')
            self.assertTrue(prompt)
        provider.complete_text.return_value = '{"options":{"user_id":99},"task":"classification"}'
        self.assertEqual(llm.workflow_plan('analysis', '预测', {'options': {'user_id': 2}})[1]['options']['user_id'], 2)
        provider.complete_text.return_value = '{"options":{"shell":"bad"}}'
        with self.assertRaisesRegex(ValueError, '未登记'):
            llm.workflow_plan('training', '训练', {})

    def test_graph_planner_handles_task_echo_and_rejects_task_switch(self):
        provider = Mock()
        provider.complete_text.return_value = '{"task":"recommendation","user_id":2}'
        llm = TaskLLM(provider)
        self.assertEqual(llm.graph_plan('recommendation', '推荐', {}), {'user_id': 2})
        provider.complete_text.return_value = '{"task":"links"}'
        with self.assertRaisesRegex(ValueError, '不能改变'):
            llm.graph_plan('recommendation', '推荐', {})


if __name__ == '__main__':
    unittest.main()
