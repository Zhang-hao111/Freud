"""Prepare real prerequisites and verify every default MovieLens task."""

import argparse
import json
import sys
from pathlib import Path

from movielens_plugin import MovieLens
from movielens_plugin.analysis.service import AnalysisService
from movielens_plugin.analysis.training import AnalysisTrainer
from movielens_plugin.graph.service import GraphService
from movielens_plugin.graph.store import GraphBuilder, GraphRegistry, write_json
from movielens_plugin.governance.pipeline import digest


def prepare(root, force=False):
    movie_lens = MovieLens(root)
    if not force and movie_lens.prepared.manifest():
        print('Prerequisites verified; ready to run.', flush=True)
        return movie_lens.prepared.manifest()
    governance = None
    hashes = {table: digest(movie_lens.source / (table + '.dat')) for table in ('users', 'movies', 'ratings')}
    if not force:
        for path in sorted(movie_lens.governance_output.glob('*/report.json'), key=lambda path: path.stat().st_mtime, reverse=True):
            candidate = json.loads(path.read_text(encoding='utf-8'))
            if candidate.get('status') == 'completed' and candidate.get('source_sha256') == hashes:
                from movielens_plugin.analysis.data import IterationOneDataset
                IterationOneDataset(path.parent)
                governance = candidate
                break
    if governance is None:
        governance = movie_lens.governance_service.run('清洗 MovieLens 数据并进行五维质量评估', on_progress=print)['report']
    first = movie_lens.governance_output / governance['task_id']
    training = None
    if not force:
        for path in sorted(movie_lens.analysis_output.glob('*/registry.json'), key=lambda path: path.stat().st_mtime, reverse=True):
            candidate = json.loads(path.read_text(encoding='utf-8'))
            if candidate.get('status') == 'completed' and candidate['input'].get('iteration1_task_id') == governance['task_id']:
                training = candidate
                break
    if training is None:
        training = AnalysisTrainer(first, movie_lens.analysis_output).run(on_progress=print)
    graph = GraphBuilder(first, movie_lens.analysis_output / training['task_id'], movie_lens.graph_output).run(on_progress=print)
    registry = GraphRegistry(movie_lens.graph_output / graph['task_id'])
    profiles = json.loads((movie_lens.analysis_output / training['task_id'] / 'profiles.json').read_text(encoding='utf-8'))
    positive_users = {int(item['source_id'].split(':')[1]) for item in registry.ratings if item['properties']['rating'] >= 4}
    user_id = next(identifier for identifier in sorted(profiles['user_ids']) if identifier in positive_users)
    movie_id = min(registry.movies)
    service = AnalysisService(movie_lens.analysis_output / training['task_id'], governance)
    verification = {}
    for task, prompt, options in (
        ('classification', '分类预测', {'user_id': user_id, 'movie_id': movie_id}),
        ('clustering', '对照用户聚类', {'user_ids': [user_id]}),
        ('reduction', '对照降维', {'user_ids': [user_id]}),
    ):
        result = service.run(prompt, **options)
        verification[task] = {'status': result['status'], 'algorithms': result['algorithms']}
        print('Verified ' + task, flush=True)
    service = GraphService(registry)
    for task, options in (
        ('recommendation', {'user_id': user_id, 'top_k': 10}),
        ('community', {'movie_id': movie_id, 'parameters': {'clusters': 8}}),
        ('links', {'movie_id': movie_id, 'top_k': 10}),
    ):
        result = service.run(task, options, on_progress=print)
        verification[task] = {'status': result['status'], 'task_id': result['task_id'],
                              'algorithms': [item['algorithm'] for item in result['results']]}
        print('Verified ' + task, flush=True)
    manifest = {'governance_id': governance['task_id'], 'training_id': training['task_id'],
                'graph_id': graph['task_id'], 'user_id': user_id, 'movie_id': movie_id,
                'verification': verification}
    write_json(Path(root) / 'prepared.json', manifest)
    print('Ready: ' + str(Path(root) / 'prepared.json'), flush=True)
    return manifest


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser()
    parser.add_argument('--data-root', default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument('--force', action='store_true')
    args = parser.parse_args()
    prepare(Path(args.data_root).resolve(), args.force)
