"""Standard-library entry point for real Hadoop Streaming inside WSL."""

import argparse
import importlib.util
import json
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--runtime', required=True)
    parser.add_argument('--task-id', required=True)
    parser.add_argument('--source-version')
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
    spec = importlib.util.spec_from_file_location('freud_hadoop_pipeline', Path(__file__).with_name('pipeline.py'))
    pipeline = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pipeline)
    runtime = Path(args.runtime)
    runner = pipeline.HadoopPipeline(args.source, args.output, hadoop=str(runtime / 'hadoop'),
                                     streaming_jar=str(runtime / 'streaming.jar'),
                                     hdfs_root=str(runtime.parent / 'governance-staging'))
    report = runner.run(task_id=args.task_id, expected_source_version=args.source_version,
                        on_progress=lambda phase: print(json.dumps({'progress': phase}), flush=True))
    print(json.dumps({'report': report}), flush=True)


if __name__ == '__main__':
    main()
