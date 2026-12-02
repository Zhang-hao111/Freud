"""装配 MovieLens 治理、训练和分析任务。"""

import os
from pathlib import Path
from dataclasses import replace

from movielens_plugin.tasks.analysis import AnalysisTasks
from movielens_plugin.tasks.governance import GovernanceTasks
from movielens_plugin.tasks.training import TrainingTasks
from movielens_plugin.tasks.graph import GraphTasks
from movielens_plugin.resources import resource_reader
from movielens_plugin.task_llm import TaskLLM
from movielens_plugin.governance.service import GovernanceService
from movielens_plugin.prepared import PreparedArtifacts


class MovieLens(GovernanceTasks, TrainingTasks, AnalysisTasks, GraphTasks):
    def __init__(self, root, provider=None, source=None, governance_output=None, analysis_output=None):
        root = Path(root)
        self.result_llm = TaskLLM(provider) if provider else None
        self.governance_output = Path(governance_output or root / 'governance-runs')
        self.analysis_output = Path(analysis_output or root / 'analysis-runs')
        self.graph_output = root / 'graph-runs'
        self.source = Path(source or root / 'ml-1m' / 'ml-1m')
        hadoop = os.environ.get('HADOOP_CMD', 'hadoop')
        self.governance_service = GovernanceService(
            self.source, self.governance_output, hadoop,
            os.environ.get('HADOOP_STREAMING_JAR'), os.environ.get('HADOOP_PYTHON', 'python3'),
        )
        self.prepared = PreparedArtifacts(self, root)

    def register_task(self, workflows, name, task):
        def run(session, state, text, request, emit):
            previous_training = state.get('training_id')
            if self.prepared.seed(state) and previous_training:
                emit({'type': 'progress', 'content': '已切换到相同清洗版本的全用户产物，历史结果文件保留原版本'})
            if self.result_llm and name not in ('recommendation', 'community', 'links'):
                emit({'type': 'progress', 'content': 'LLM 理解需求并规划本地任务'})
                text, request, summary = self.result_llm.workflow_plan(name, text, request)
                emit({'type': 'progress', 'content': 'LLM 计划：' + summary})
            return task.run(session, state, text, request, emit)
        workflows.register(name, replace(task, run=run,
                           defaults=lambda session: self.prepared.defaults(name, session)))


def install_movie_lens(runtime, source=None, governance_output=None, analysis_output=None):
    root = os.environ.get('MOVIELENS_ROOT', runtime.config.get('launch_dir', runtime.config['workspace']))
    movie_lens = MovieLens(root, runtime['models'].provider, source, governance_output, analysis_output)
    workflows = runtime['workflows']
    movie_lens.install_governance(workflows)
    movie_lens.install_training(workflows)
    movie_lens.install_analysis(workflows)
    movie_lens.install_graph(workflows)
    workflows.register_resource('movielens', resource_reader(movie_lens))
