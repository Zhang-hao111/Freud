"""Read-only raw data previews and complete knowledge graph inspection."""

from movielens_plugin.graph.browsing import read_graph


RAW_FILES = ('README', 'movies.dat', 'ratings.dat', 'users.dat')


def resource_reader(movie_lens):
    def read(parameters, session):
        action = parameters.get('action', 'files')
        source = movie_lens.source.resolve()
        if action == 'files':
            return {'files': [{'name': name, 'bytes': (source / name).stat().st_size}
                              for name in RAW_FILES if (source / name).is_file()
                              and (source / name).resolve().parent == source]}
        if action == 'preview':
            name = parameters.get('name')
            if name not in RAW_FILES:
                raise ValueError('文件不在原始数据白名单中')
            path = (source / name).resolve()
            if path.parent != source or not path.is_file():
                raise ValueError('原始数据文件不存在')
            offset = int(parameters.get('offset', '0'))
            if offset < 0 or offset > path.stat().st_size:
                raise ValueError('预览位置无效')
            lines = []
            with path.open('rb') as stream:
                stream.seek(offset)
                for _ in range(100):
                    line = stream.readline(8192)
                    if not line:
                        break
                    lines.append(line.decode('iso-8859-1').rstrip('\r\n'))
                next_offset = stream.tell()
            return {'name': name, 'offset': offset, 'next_offset': next_offset,
                    'eof': next_offset >= path.stat().st_size, 'lines': lines,
                    'encoding': 'ISO-8859-1', 'bytes': path.stat().st_size}
        if action in {'graph', 'status', 'graph-full', 'graph-entity', 'graph-relation'}:
            try:
                registry = movie_lens.graph_registry(session)
            except (ValueError, FileNotFoundError) as error:
                return {'status': 'unavailable', 'reason': str(error)}
            if action == 'status':
                return registry.report
            if action in {'graph-full', 'graph-entity', 'graph-relation'}:
                return read_graph(registry, parameters)
            center = parameters.get('node')
            if center and center not in registry.entities:
                raise ValueError('图谱中没有此节点')
            if center:
                nearby = [relation for relation in registry.graph['relations']
                          if center in {relation['source_id'], relation['target_id']}][:80]
                ids = {center} | {item[key] for item in nearby for key in ('source_id', 'target_id')}
            else:
                users = list(registry.users)[:4]
                nearby = [item for item in registry.ratings if int(item['source_id'].split(':')[1]) in users][:30]
                ids = {item[key] for item in nearby for key in ('source_id', 'target_id')}
            for relation in registry.graph['relations']:
                if relation['kind'] == 'belongs_to' and relation['source_id'] in ids:
                    ids.add(relation['target_id'])
                    nearby.append(relation)
            nodes = [registry.entities[identifier] for identifier in sorted(ids)]
            selected = session.data.get('workflows', {}).get('graph_query_id') if session else None
            query = movie_lens.graph_job(session, selected) if selected else None
            if query and query.get('graph_version') != registry.report['graph_version']:
                query = None
            return {'status': 'completed', 'report': registry.report, 'nodes': nodes,
                    'relations': nearby, 'query': query, 'sample_only': True}
        raise ValueError('未知资源请求')
    return read
