"""Validated reusable prerequisites and editable task examples."""

import json
import re
from pathlib import Path
from threading import RLock

from movielens_plugin.analysis.data import digest
from movielens_plugin.analysis.data import PROFILE_VERSION
from movielens_plugin.graph.store import GraphRegistry
from movielens_plugin.graph.store import GRAPH_SCHEMA


class PreparedArtifacts:
    def __init__(self, movie_lens, root):
        self.movie_lens = movie_lens
        self.path = Path(root) / 'prepared.json'
        self.lock = RLock()
        self._key = None
        self._manifest = {}
        self._registry_key = None
        self._registry = None

    def manifest(self):
        with self.lock:
            if not self.path.is_file():
                return {}
            files = [self.path, *(self.movie_lens.source / (table + '.dat') for table in ('users', 'movies', 'ratings'))]
            try:
                key = tuple((path.stat().st_mtime_ns, path.stat().st_size) for path in files)
                if key == self._key:
                    return self._manifest
                manifest = json.loads(self.path.read_text(encoding='utf-8'))
                if any(not re.fullmatch('[0-9a-f]{32}', manifest.get(name, ''))
                       for name in ('governance_id', 'training_id', 'graph_id')):
                    return {}
                governance = self.movie_lens.governance_service.get(manifest['governance_id'])
                if not governance or governance['status'] != 'completed':
                    return {}
                if any(digest(self.movie_lens.source / (table + '.dat')) != expected
                       for table, expected in governance['report']['source_sha256'].items()):
                    return {}
                training = json.loads((self.movie_lens.analysis_output / manifest['training_id'] / 'registry.json').read_text(encoding='utf-8'))
                if training.get('status') != 'completed' or training['profiles'].get('version') != PROFILE_VERSION:
                    return {}
                expected = {name: governance['report'][name] for name in ('data_version', 'T1', 'T2')}
                if any(training['input'].get(name) != value for name, value in expected.items()):
                    return {}
                expected['analysis_version'] = training['analysis_version']
                registry = self.registry(manifest['graph_id'], expected)
                if registry.report.get('schema') != GRAPH_SCHEMA:
                    return {}
                self._manifest, self._key = manifest, key
                return manifest
            except (ValueError, KeyError, FileNotFoundError):
                return {}

    def registry(self, identifier, expected):
        with self.lock:
            directory = self.movie_lens.graph_output / identifier
            files = [directory / name for name in ('registry.json', 'graph.json', 'evaluation.json')]
            key = (str(directory), tuple((path.stat().st_mtime_ns, path.stat().st_size) for path in files))
            if key != self._registry_key:
                self._registry = GraphRegistry(directory, expected)
                self._registry_key = key
            elif any(self._registry.report['input'].get(name) != value for name, value in expected.items()):
                raise ValueError('知识图谱与当前对话数据版本或时间边界不一致')
            return self._registry

    def seed(self, state):
        manifest = self.manifest()
        if not manifest:
            return False
        if any(state.get(name) for name in ('governance_id', 'training_id', 'graph_id')):
            try:
                training_id = state.get('training_id')
                if not isinstance(training_id, str) or not re.fullmatch('[0-9a-f]{32}', training_id):
                    return False
                training = json.loads((self.movie_lens.analysis_output / training_id / 'registry.json').read_text(encoding='utf-8'))
                if training['profiles'].get('version') == PROFILE_VERSION:
                    return False
                job = self.movie_lens.governance_service.get(manifest['governance_id'])
                if any(training['input'].get(key) != job['report'][key] for key in ('data_version', 'cleaned_sha256', 'T1', 'T2')):
                    return False
                current_governance = state.get('governance_id')
                if current_governance:
                    current = self.movie_lens.governance_service.get(current_governance)
                    if not current or current['report']['data_version'] != job['report']['data_version']:
                        return False
            except (KeyError, ValueError, FileNotFoundError):
                return False
            state.pop('graph_query_id', None)
        for name in ('governance', 'training', 'graph'):
            identifier = manifest[name + '_id']
            state[name + '_id'] = identifier
            identifiers = state.setdefault(name + '_ids', [])
            if identifier not in identifiers:
                identifiers.append(identifier)
        state['analysis_governance_id'] = manifest['governance_id']
        return True

    def defaults(self, task, session=None):
        state = dict(session.data.get('workflows', {})) if session else {}
        self.seed(state)
        manifest = self.manifest()
        user_id, movie_id = manifest.get('user_id', 1), manifest.get('movie_id', 1)
        prompts = {
            'governance': '清洗 MovieLens 数据，比较清洗前后的五维质量评分，说明异常处置和时间边界。',
            'training': '使用清洗后的数据训练并对照分类、聚类与降维的六种算法。',
            'analysis': f'对全部清洗用户和电影 {movie_id} 做分类预测，对照两种分类算法的高分概率。',
            'graph-build': '使用前两轮的清洗和模型产物构建知识图谱，并校验版本和训练截止时间。',
            'recommendation': f'为用户 {user_id} 推荐 10 部未看过的电影，对照两种推荐算法并解释依据。',
            'community': f'发现电影社区，查看电影 {movie_id} 所在社区，对照两种算法。',
            'links': f'以电影 {movie_id} 为种子，对照两种链接分析算法，返回前 10 部电影。',
        }
        values, options = {}, {}
        if task == 'training':
            values = {'iteration1_id': state.get('governance_id', '')}
            options = {'min_history': 2, 'clusters': 3, 'dbscan_eps': 1.5,
                       'dbscan_min_samples': 2, 'target_dimensions': 2}
        elif task == 'analysis':
            values = {'user_ids': 'all', 'movie_id': str(movie_id)}
        elif task == 'graph-build':
            options = {name: state.get(key, '') for name, key in
                       (('iteration1_id', 'governance_id'), ('iteration2_id', 'training_id'))}
        elif task == 'recommendation':
            values, options = {'user_id': str(user_id)}, {'top_k': 10}
        elif task in ('community', 'links'):
            values = {'movie_id': str(movie_id)}
            options = {'parameters': {'clusters': 8}} if task == 'community' else {'top_k': 10}
        defaults = {'prompt': prompts[task], 'values': values, 'options': options}
        if task == 'analysis':
            defaults['examples'] = [
                {'label': '分类预测', 'prompt': prompts[task], 'values': values, 'options': {}},
                {'label': '用户聚类', 'prompt': '对照两种用户聚类算法，解释这些用户的群体与噪声标记。',
                 'values': {'user_ids': 'all', 'movie_id': ''}, 'options': {}},
                {'label': '降维对照', 'prompt': '对照 PCA 和 Truncated SVD 的降维坐标、保留方差与聚类变化。',
                 'values': {'user_ids': 'all', 'movie_id': ''}, 'options': {}},
            ]
        return defaults
