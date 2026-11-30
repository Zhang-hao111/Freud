"""Install an isolated Hadoop local MapReduce runtime for WSL/Linux."""

import argparse
import os
from pathlib import Path
from urllib.request import urlretrieve


ARTIFACTS = {
    'api.jar': 'org/apache/hadoop/hadoop-client-api/3.3.6/hadoop-client-api-3.3.6.jar',
    'runtime.jar': 'org/apache/hadoop/hadoop-client-runtime/3.3.6/hadoop-client-runtime-3.3.6.jar',
    'streaming.jar': 'org/apache/hadoop/hadoop-streaming/3.3.6/hadoop-streaming-3.3.6.jar',
    'slf4j-api.jar': 'org/slf4j/slf4j-api/1.7.36/slf4j-api-1.7.36.jar',
    'slf4j-simple.jar': 'org/slf4j/slf4j-simple/1.7.36/slf4j-simple-1.7.36.jar',
    'commons-logging.jar': 'commons-logging/commons-logging/1.2/commons-logging-1.2.jar',
    'commons-cli.jar': 'commons-cli/commons-cli/1.2/commons-cli-1.2.jar',
    'commons-io.jar': 'commons-io/commons-io/2.8.0/commons-io-2.8.0.jar',
    'commons-lang3.jar': 'org/apache/commons/commons-lang3/3.12.0/commons-lang3-3.12.0.jar',
}


def install(root):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    for name, location in ARTIFACTS.items():
        target = root / name
        if not target.is_file():
            print('Download ' + name, flush=True)
            temporary = target.with_suffix('.download')
            urlretrieve('https://repo.maven.apache.org/maven2/' + location, temporary)
            temporary.replace(target)
    settings = {
        'core-site.xml': {'fs.defaultFS': 'file:///'},
        'mapred-site.xml': {'mapreduce.framework.name': 'local',
                            'mapreduce.local.map.tasks.maximum': '1',
                            'mapreduce.local.reduce.tasks.maximum': '1'},
        'hdfs-site.xml': {}, 'yarn-site.xml': {},
    }
    for name, properties in settings.items():
        body = ''.join(f'<property><name>{key}</name><value>{value}</value></property>'
                       for key, value in properties.items())
        (root / name).write_text('<configuration>' + body + '</configuration>\n', encoding='utf-8')
    launcher = root / 'hadoop'
    launcher.write_text('''#!/bin/sh
set -eu
runtime=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
action=$1
shift
case "$action" in
  fs) main=org.apache.hadoop.fs.FsShell ;;
  jar) main=org.apache.hadoop.streaming.HadoopStreaming; shift ;;
  *) echo "Supported Hadoop commands: fs, jar" >&2; exit 2 ;;
esac
exec java -Xmx2g -Dorg.slf4j.simpleLogger.defaultLogLevel=warn -cp "$runtime/*:$runtime" "$main" "$@"
''', encoding='utf-8', newline='\n')
    if os.name != 'nt':
        launcher.chmod(0o755)
    return launcher


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--directory', default=str(Path(__file__).resolve().parents[1] / '.runtime/hadoop'))
    install(parser.parse_args().directory)
