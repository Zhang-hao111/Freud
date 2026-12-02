"""Complete graph transport and paginated inspection without sampling."""


def page_number(parameters, name, default, maximum):
    try:
        value = int(parameters.get(name, default))
    except (TypeError, ValueError):
        raise ValueError(f'{name} 必须为整数') from None
    if not 0 <= value <= maximum:
        raise ValueError(f'{name} 超出允许范围')
    return value


def read_graph(registry, parameters):
    requested_version = parameters.get('version')
    version = registry.report['graph_version']
    if requested_version and requested_version != version:
        raise ValueError('图谱版本已改变，请重新加载完整图谱')
    action = parameters['action']
    entities = registry.graph['entities']
    relations = registry.graph['relations']
    if action == 'graph-relation':
        position = page_number(parameters, 'index', 0, len(relations) - 1)
        return {'status': 'completed', 'graph_version': version, 'relation': relations[position]}
    if action == 'graph-full':
        offset = page_number(parameters, 'offset', 0, len(relations))
        limit = page_number(parameters, 'limit', 20000, 50000)
        if limit == 0:
            raise ValueError('limit 必须大于零')
        positions = registry.entity_positions
        end = min(offset + limit, len(relations))
        edges = [[positions[item['source_id']], positions[item['target_id']],
                  item['properties'].get('rating', 0), item['properties'].get('timestamp', 0)]
                 for item in relations[offset:end]]
        payload = {'status': 'completed', 'graph_version': version, 'offset': offset,
                   'next_offset': end, 'eof': end == len(relations), 'total_relations': len(relations),
                   'total_nodes': len(entities), 'edges': edges,
                   'edge_fields': ['source_index', 'target_index', 'rating', 'timestamp'],
                   'sample_only': False}
        if offset == 0:
            payload['nodes'] = [
                {'id': item['id'], 'kind': item['kind'],
                 'label': item['properties'].get('title') or item['properties'].get('name')
                          or f"用户 {item['properties']['user_id']}",
                 'training_active': item['properties'].get('training_active'),
                 'genres': item['properties'].get('genres', [])}
                for item in entities]
            payload['report'] = registry.report
        return payload
    if action == 'graph-entity':
        identifier = parameters.get('node')
        if identifier not in registry.entities:
            raise ValueError('图谱中没有此节点')
        indices = registry.incident_relations[identifier]
        offset = page_number(parameters, 'offset', 0, len(indices))
        limit = page_number(parameters, 'limit', 50, 200)
        if limit == 0:
            raise ValueError('limit 必须大于零')
        end = min(offset + limit, len(indices))
        selected = [relations[index] for index in indices[offset:end]]
        neighbors = {item[key] for item in selected for key in ('source_id', 'target_id')}
        return {'status': 'completed', 'graph_version': version, 'node': registry.entities[identifier],
                'relations': selected, 'nodes': [registry.entities[key] for key in sorted(neighbors)],
                'total_relations': len(indices), 'offset': offset, 'next_offset': end,
                'eof': end == len(indices), 'sample_only': False}
    raise ValueError('未知图谱浏览请求')
