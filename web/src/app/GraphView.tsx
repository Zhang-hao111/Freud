import { useRef, useState } from 'react'
import { resource } from './DataPanel.js'

type GraphNode = { id: string; kind: string; properties: Record<string, unknown>; source: string; graph_version: string; training_cutoff: string }
type Relation = { id: string; source_id: string; target_id: string; kind: string; properties: Record<string, unknown>; source: string }
export type GraphData = {
  status: string; reason?: string; nodes: GraphNode[]; relations: Relation[]
  report?: { graph_version: string; counts: { entities: number; relations: number }; input: { T1: string } }
  query?: { results: { algorithm: string; subgraph?: { movie_ids: number[]; edges: { source: number; target: number; weight: number }[] }; assignments?: Record<string, number>; communities?: { community: number; representatives: { movie_id: number; title: string }[] }[] }[] }
}

const colors: Record<string, string> = { user: '#6366f1', movie: '#159b82', genre: '#d59b30' }
const label = (node: GraphNode) => String(node.properties.title || node.properties.name || `用户 ${node.properties.user_id}`)

export function GraphView({ initial, sessionId, onClose }: { initial: GraphData; sessionId?: string; onClose: () => void }) {
  const [data, setData] = useState(initial)
  const [selected, setSelected] = useState<GraphNode | Relation | null>(null)
  const [kind, setKind] = useState('user')
  const [identifier, setIdentifier] = useState('')
  const [error, setError] = useState('')
  const sequence = useRef(0)
  async function locate(node?: string) {
    const current = ++sequence.current
    try {
      const value = await resource('graph', { ...(sessionId ? { session_id: sessionId } : {}), ...(node ? { node } : {}) })
      if (current === sequence.current) { setData(value); setError(''); setSelected(value.nodes?.find((item: GraphNode) => item.id === node) || null) }
    } catch (failure) { if (current === sequence.current) setError(String(failure)) }
  }
  const groups = ['user', 'movie', 'genre'].map(category => data.nodes.filter(node => node.kind === category))
  const height = Math.max(650, Math.max(...groups.map(group => group.length)) * 28 + 70)
  const positions = new Map<string, { x: number; y: number }>()
  groups.forEach((group, column) => group.forEach((node, index) => positions.set(node.id, { x: 100 + column * 330, y: 65 + index * (height - 100) / Math.max(1, group.length - 1) })))
  return <div className="graph-browser" role="dialog" aria-modal="true" aria-label="知识图谱浏览器">
    <header><div><h2>知识图谱浏览器</h2><small>{data.report?.graph_version} · 仅显示可追溯的训练期关系</small></div><button onClick={onClose}>返回对话 ×</button></header>
    <form className="graph-search" onSubmit={event => { event.preventDefault(); void locate(`${kind}:${identifier.trim()}`) }}><select aria-label="实体类型" value={kind} onChange={event => setKind(event.target.value)}><option value="user">用户</option><option value="movie">电影</option><option value="genre">类型</option></select><input aria-label="实体标识" placeholder={kind === 'genre' ? '例如 Drama' : '输入 ID'} value={identifier} onChange={event => setIdentifier(event.target.value)} required /><button>定位节点</button><button type="button" onClick={() => void locate()}>重置样例</button><span>{data.nodes.length} 个节点 / {data.relations.length} 条关系（局部样例）</span></form>
    {error && <p className="error" role="alert">{error}</p>}
    <div className="graph-browser-body"><div className="graph-canvas"><svg viewBox={`0 0 1000 ${height}`} role="img" aria-label="用户评分电影及电影所属类型的局部知识图谱">
      {['用户', '电影', '类型'].map((name, index) => <text key={name} x={100 + index * 330} y="25" fill="currentColor">{name}</text>)}
      {data.relations.map(relation => { const source = positions.get(relation.source_id), target = positions.get(relation.target_id); return source && target ? <line key={relation.id} x1={source.x} y1={source.y} x2={target.x} y2={target.y} stroke={selected?.id === relation.id ? '#e15e46' : '#b1c5c0'} strokeWidth={selected?.id === relation.id ? 3 : 1} onClick={() => setSelected(relation)}><title>{relation.kind} · {relation.id} {JSON.stringify(relation.properties)}</title></line> : null })}
      {data.nodes.map(node => { const point = positions.get(node.id)!; return <g key={node.id} tabIndex={0} role="button" aria-label={node.id} onClick={() => setSelected(node)} onKeyDown={event => { if (event.key === 'Enter') setSelected(node) }}><circle cx={point.x} cy={point.y} r={selected?.id === node.id ? 7 : 5} fill={colors[node.kind]} /><text x={point.x + 10} y={point.y + 4} fontSize="11" fill="currentColor">{label(node).slice(0, 28)}</text><title>{node.id} · {label(node)}</title></g> })}
    </svg></div><aside className="node-details"><h3>节点与关系详情</h3>{selected ? <><strong>{selected.id}</strong><pre>{JSON.stringify(selected, null, 2)}</pre>{'kind' in selected && ['user', 'movie', 'genre'].includes(selected.kind) && <button onClick={() => void locate(selected.id)}>展开该节点关联</button>}</> : <p>点击节点或连线查看原始属性、评分、来源、版本和训练截止时间。</p>}<p>蓝色：用户 · 绿色：电影 · 黄色：类型。显示的是有界局部图，不代表全部图谱。</p></aside></div>
    {data.query?.results.filter(result => result.subgraph).map(result => {
      const graph = result.subgraph!
      const points = new Map(graph.movie_ids.map((movieId, index) => [movieId, { x: 220 + 170 * Math.cos(index / graph.movie_ids.length * 2 * Math.PI), y: 220 + 170 * Math.sin(index / graph.movie_ids.length * 2 * Math.PI) }]))
      return <section className="community-preview" key={result.algorithm}><h3>{result.algorithm} · 代表性社区子图</h3><svg viewBox="0 0 440 440" role="img" aria-label="电影社区样例子图">{graph.edges.map(edge => { const source = points.get(edge.source)!, target = points.get(edge.target)!; return <line key={`${edge.source}-${edge.target}`} x1={source.x} y1={source.y} x2={target.x} y2={target.y} stroke="#bdccc8" /> })}{graph.movie_ids.map(movieId => { const point = points.get(movieId)!; return <g key={movieId} onClick={() => void locate(`movie:${movieId}`)}><circle cx={point.x} cy={point.y} r="6" fill={['#6366f1', '#159b82', '#d59b30', '#d26786'][(result.assignments?.[String(movieId)] || 0) % 4]} /><text x={point.x + 7} y={point.y} fontSize="10" fill="currentColor">{movieId}</text></g> })}</svg></section>
    })}
  </div>
}
