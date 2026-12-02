import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from movielens_plugin.analysis.data import digest
from movielens_plugin.analysis.training import AnalysisTrainer
from movielens_plugin.analysis.service import AnalysisService
from movielens_plugin.analysis.reporting import query_markdown
from movielens_plugin.graph.browsing import read_graph
from movielens_plugin.graph.service import GraphService, markdown
from movielens_plugin.graph.store import GraphBuilder, GraphRegistry
from tests.test_analysis import create_iteration1_run


class FullPopulationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temporary.name)
        first = create_iteration1_run(cls.root)
        for table, extra in [('users', '2006040::M::25::1::00000\n'),
                             ('movies', '18::Cold Movie (2000)::Drama\n')]:
            with (first / 'cleaned' / (table + '.dat')).open('a', encoding='iso-8859-1') as stream:
                stream.write(extra)
        report = json.loads((first / 'report.json').read_text())
        hashes = {table: digest(first / 'cleaned' / (table + '.dat')) for table in ('users', 'movies', 'ratings')}
        report.update(cleaned_sha256=hashes, data_version=hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()[:16])
        (first / 'report.json').write_text(json.dumps(report), encoding='utf-8')
        cls.training = AnalysisTrainer(first, cls.root / 'analysis').run()
        cls.analysis = AnalysisService(cls.root / 'analysis')
        cls.report = GraphBuilder(first, cls.root / 'analysis' / cls.training['task_id'], cls.root / 'graphs').run()
        cls.registry = GraphRegistry(cls.root / 'graphs')

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def test_all_entities_including_cold_start_are_preserved(self):
        self.assertEqual(self.training['profiles']['users'], 9)
        self.assertEqual(self.report['counts']['users'], 9)
        self.assertEqual(self.report['counts']['movies'], 9)
        self.assertFalse(self.registry.users[2006040]['properties']['training_active'])
        self.assertFalse(self.registry.movies[18]['properties']['training_active'])
        self.assertEqual(self.report['counts']['ratings'], 48)
        self.assertEqual(self.registry.users[2006040]['properties']['analysis']['profile']['history_status'], 'no_history')

    def test_every_analysis_supports_all_users_and_cold_start(self):
        for prompt in ('分类预测', '用户聚类', '降维对照'):
            job = self.analysis.run(prompt, user_ids='all', movie_id=18)
            for result in job['results']:
                records = result['coordinates'] if job['task'] == 'reduction' else result['users']
                self.assertEqual({record['user_id'] for record in records}, set(self.registry.users))
            self.assertIn('9', query_markdown(job, '/artifacts'))
        result = self.analysis.run('分类预测', user_id=2006040, movie_id=18)['results'][0]
        self.assertEqual(result['history_status'], 'insufficient')
        self.assertTrue(0 <= result['positive_probability'] <= 1)

    def test_cold_start_recommendation_and_links_are_explicit_prior_results(self):
        service = GraphService(self.registry)
        job = service.run('recommendation', {'user_id': 2006040, 'top_k': 3})
        self.assertIn('非个性化', markdown(job))
        for result in job['results']:
            self.assertTrue(result['cold_start'])
            self.assertEqual(len(result['recommendations']), 3)
            for item in result['recommendations']:
                self.assertFalse(item['evidence']['personalized'])
                self.assertNotIn('history_relation', item['evidence'])
        for result in service.run('links', {'user_id': 2006040, 'top_k': 3})['results']:
            self.assertTrue(result['cold_start'])
            self.assertAlmostEqual(result['metrics']['score_sum'], 1)
        for result in service.run('community', {'movie_id': 18, 'parameters': {'clusters': 3}})['results']:
            self.assertEqual(result['target_movie']['movie_id'], 18)
            self.assertEqual(len(result['assignments']), 9)

    def test_full_graph_pagination_reconstructs_every_node_and_relation(self):
        edges, offset, nodes = [], 0, None
        while True:
            page = read_graph(self.registry, {'action': 'graph-full', 'offset': str(offset), 'limit': '7'})
            self.assertFalse(page['sample_only'])
            if offset == 0:
                nodes = page['nodes']
            else:
                self.assertNotIn('nodes', page)
            edges.extend(page['edges'])
            if page['eof']:
                break
            offset = page['next_offset']
        self.assertEqual({node['id'] for node in nodes}, set(self.registry.entities))
        self.assertEqual(len(edges), len(self.registry.graph['relations']))
        for edge, relation in zip(edges, self.registry.graph['relations']):
            self.assertEqual(nodes[edge[0]]['id'], relation['source_id'])
            self.assertEqual(nodes[edge[1]]['id'], relation['target_id'])
            self.assertEqual(edge[2], relation['properties'].get('rating', 0))

    def test_all_node_relations_are_reachable_and_zero_degree_is_supported(self):
        for identifier in ('user:1', 'movie:10', 'genre:Drama', 'user:2006040'):
            selected, offset = [], 0
            while True:
                page = read_graph(self.registry, {'action': 'graph-entity', 'node': identifier, 'offset': str(offset), 'limit': '2'})
                selected.extend(page['relations'])
                if page['eof']:
                    break
                offset = page['next_offset']
            expected = [item for item in self.registry.graph['relations'] if identifier in (item['source_id'], item['target_id'])]
            self.assertEqual(selected, expected)
            self.assertEqual(page['total_relations'], len(expected))

    def test_invalid_pagination_and_mixed_versions_are_rejected(self):
        for parameters in ({'offset': '-1'}, {'limit': '0'}, {'limit': '50001'}, {'version': 'old'}, {'offset': 'bad'}):
            with self.assertRaises(ValueError):
                read_graph(self.registry, {'action': 'graph-full', **parameters})
        with self.assertRaises(ValueError):
            read_graph(self.registry, {'action': 'graph-entity', 'node': 'user:missing'})

    def test_clicked_relation_resolves_exact_provenance_by_full_graph_index(self):
        for position in (0, len(self.registry.graph['relations']) - 1):
            response = read_graph(self.registry, {'action': 'graph-relation', 'index': str(position),
                                                   'version': self.report['graph_version']})
            self.assertEqual(response['relation'], self.registry.graph['relations'][position])
            self.assertIn('source', response['relation'])
        for parameters in ({'index': '-1'}, {'index': str(len(self.registry.graph['relations']))},
                           {'index': '0', 'version': 'old'}):
            with self.assertRaises(ValueError):
                read_graph(self.registry, {'action': 'graph-relation', **parameters})


if __name__ == '__main__':
    unittest.main()
