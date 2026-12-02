import { useEffect, useRef, useState } from 'react'
import { resource } from './DataPanel.js'
import { GraphCanvas, type OverviewNode, type OverviewEdge } from './GraphCanvas.js'
import { GraphLayered } from './GraphLayered.js'

type GraphNode = { id: string; kind: string; properties: Record<string, unknown>; source: string; graph_version: string; training_cutoff: string }
type Relation = { id: string; source_id: string; target_id: string; kind: string; properties: Record<string, unknown>; source: string }
export type GraphData = {
  status: string; reason?: string; nodes: GraphNode[]; relations: Relation[]
  report?: { graph_version: string; counts: { entities: number; relations: number }; input: { T1: string } }
  query?: { results: { algorithm: string; subgraph?: { movie_ids: number[]; edges: { source: number; target: number; weight: number }[] }; assignments?: Record<string, number>; communities?: { community: number; representatives: { movie_id: number; title: string }[] }[] }[] }
}
type CompleteGraph = { nodes: OverviewNode[]; edges: OverviewEdge[]; version: string }
type EntityPage = { node: GraphNode; relations: Relation[]; nodes: GraphNode[]; total_relations: number; offset: number; next_offset: number; eof: boolean }

export function GraphView({ initial, sessionId, onClose }: { initial: GraphData; sessionId?: string; onClose: () => void }) {
  const [graph, setGraph] = useState<CompleteGraph | null>(null)
  const [loaded, setLoaded] = useState(0)
  const [total, setTotal] = useState(initial.report?.counts.relations || 0)
  const [selectedId, setSelectedId] = useState<string>()
  const [focusId, setFocusId] = useState<string>()
  const [viewMode, setViewMode] = useState<'related' | 'complete'>('related')
  const [detail, setDetail] = useState<EntityPage | null>(null)
  const [relation, setRelation] = useState<Relation | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [kind, setKind] = useState('user')
  const [identifier, setIdentifier] = useState('')
  const [search, setSearch] = useState('')
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const sequence = useRef(0)
  const detailAbort = useRef<AbortController>()
  const session: Record<string, string> = sessionId ? { session_id: sessionId } : {}

  useEffect(() => {
    const controller = new AbortController()
    setGraph(null); setLoaded(0); setError(''); setDetail(null); setSelectedId(undefined); setFocusId(undefined)
    async function load() {
      const edges: OverviewEdge[] = []
      let offset = 0, version = '', nodes: OverviewNode[] = []
      while (!controller.signal.aborted) {
        const page = await resource('graph-full', { ...(sessionId ? { session_id: sessionId } : {}), offset: String(offset), limit: '50000', ...(version ? { version } : {}) }, controller.signal)
        if (page.status !== 'completed') throw new Error(page.reason || '图谱尚未准备完成')
        if (offset === 0) { nodes = page.nodes; version = page.graph_version; setTotal(page.total_relations) }
        if (page.graph_version !== version || page.offset !== offset || (!page.eof && page.next_offset <= offset)) throw new Error('图谱分页或版本不一致，请重新加载')
        for (const edge of page.edges) edges.push(edge)
        setLoaded(edges.length)
        if (page.eof) {
          if (edges.length !== page.total_relations || nodes.length !== page.total_nodes) throw new Error('图谱数量校验失败')
          if (!controller.signal.aborted) setGraph({ nodes, edges, version })
          return
        }
        offset = page.next_offset
      }
    }
    void load().catch(failure => { if (!controller.signal.aborted) setError(String(failure)) })
    return () => { controller.abort(); detailAbort.current?.abort(); sequence.current++ }
  }, [sessionId, initial.report?.graph_version, attempt])

  async function locate(node: string, offset = 0, expand = true) {
    if (!graph) return
    if (!graph.nodes.some(item => item.id === node)) { setError('图谱中没有此节点。节点范围为清洗后的全部合法用户和电影。'); return }
    const current = ++sequence.current
    detailAbort.current?.abort()
    const controller = new AbortController(); detailAbort.current = controller
    setSelectedId(node); setRelation(null); setDetailLoading(true); setError('')
    if (expand && offset === 0) setFocusId(node)
    if (offset === 0) setDetail(null)
    try {
      const value = await resource('graph-entity', { ...session, node, offset: String(offset), limit: '50', version: graph.version }, controller.signal)
      if (value.status !== 'completed') throw new Error(value.reason || '无法读取节点')
      if (current === sequence.current) setDetail(value)
    } catch (failure) { if (current === sequence.current && !controller.signal.aborted) setError(String(failure)) }
    finally { if (current === sequence.current) setDetailLoading(false) }
  }

  useEffect(() => {
    if (!graph) return
    const node = graph.nodes.find(item => item.kind === 'user' && item.training_active)
    if (node) void locate(node.id, 0, false)
  }, [graph])

  async function inspectRelation(index: number) {
    if (!graph) return
    const current = ++sequence.current
    detailAbort.current?.abort()
    const controller = new AbortController(); detailAbort.current = controller
    setDetailLoading(false)
    try {
      const result = await resource('graph-relation', { ...session, index: String(index), version: graph.version }, controller.signal)
      if (result.status !== 'completed') throw new Error(result.reason || '无法读取关系')
      if (sequence.current === current) { setRelation(result.relation); setError('') }
    } catch (failure) { if (sequence.current === current && !controller.signal.aborted) setError(String(failure)) }
  }

  function download() {
    if (!graph) return
    const blob = new Blob([JSON.stringify({ graph_version: graph.version, nodes: graph.nodes, edge_fields: ['source_index', 'target_index', 'rating', 'timestamp'], edges: graph.edges, scope: '全部清洗实体与训练期评分/类型关系；详细属性通过节点详情读取。' })], { type: 'application/json' })
    const url = URL.createObjectURL(blob), anchor = document.createElement('a')
    anchor.href = url; anchor.download = `movielens-complete-${graph.version}.json`; anchor.click()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
  const matches = graph && search.trim() ? graph.nodes.filter(node => `${node.id} ${node.label}`.toLowerCase().includes(search.trim().toLowerCase())).slice(0, 30) : []
  const names = new Map(detail?.nodes.map(node => [node.id, String(node.properties.title || node.properties.name || `用户 ${node.properties.user_id}`)]))
  return <div className="graph-browser" role="dialog" aria-modal="true" aria-label="知识图谱浏览器">
    <header><div><h2>完整知识图谱</h2><small>{graph?.version || initial.report?.graph_version} · 全部清洗用户和电影 · 评分关系截止训练期</small></div><button onClick={onClose}>返回对话 ×</button></header>
    {!graph && <div className="graph-loading" role="status"><p>正在加载完整图谱：{loaded.toLocaleString()} / {total.toLocaleString()} 条关系</p><progress value={loaded} max={total || 1} /><p>完整数据校验后打开可读的关联视图，也可切换全量分栏。</p></div>}
    {error && <p className="error" role="alert">{error} <button onClick={() => setAttempt(value => value + 1)}>重新加载全图</button></p>}
    {graph && <>
      <div className="graph-complete-counts" role="status">完整加载并校验：{graph.nodes.length.toLocaleString()} 个节点 / {graph.edges.length.toLocaleString()} 条关系 <button onClick={download}>下载完整图谱结构</button></div>
      <div className="graph-view-switch" aria-label="图谱展示方式"><button aria-pressed={viewMode === 'related'} onClick={() => setViewMode('related')}>关联视图</button><button aria-pressed={viewMode === 'complete'} onClick={() => setViewMode('complete')}>全量分栏</button><span>用户 → 电影 → 类型；完整数据始终保留。</span></div>
      <form className="graph-search" onSubmit={event => { event.preventDefault(); void locate(`${kind}:${identifier.trim()}`) }}>
        <select aria-label="实体类型" value={kind} onChange={event => setKind(event.target.value)}><option value="user">用户</option><option value="movie">电影</option><option value="genre">类型</option></select>
        <input aria-label="实体标识" placeholder={kind === 'genre' ? '例如 Drama' : '输入 ID'} value={identifier} onChange={event => setIdentifier(event.target.value)} required /><button>定位节点</button>
        <input aria-label="搜索全部节点" placeholder="搜索全部用户 ID / 电影名称" value={search} onChange={event => setSearch(event.target.value)} />
      </form>
      {search.trim() && <div className="graph-search-results">{matches?.length ? matches.map(node => <button key={node.id} onClick={() => { void locate(node.id); setSearch('') }}>{node.id} · {node.label}</button>) : <span>没有匹配节点</span>}<small>搜索范围为全部节点，最多显示前 30 项，请输入更具体的关键词。</small></div>}
      <div className="graph-browser-body">{viewMode === 'related'
        ? <GraphLayered nodes={graph.nodes} edges={graph.edges} version={graph.version} selectedId={selectedId} focusId={focusId}
            onSelect={node => void locate(node, 0, false)} onExpand={node => void locate(node)} onRelation={index => void inspectRelation(index)} />
        : <GraphCanvas nodes={graph.nodes} edges={graph.edges} selectedId={selectedId} onSelect={node => void locate(node, 0, false)} />}
        <aside className="node-details"><h3>实体与关系详情</h3>
          {detailLoading && <p role="status">正在读取节点关联…</p>}
          {relation && <section className="selected-relation-details"><h4>{relation.kind === 'rated' ? '用户评分关系' : '电影类型关系'}</h4><strong>{relation.id}</strong><dl className="entity-attributes"><dt>起点</dt><dd>{relation.source_id}</dd><dt>终点</dt><dd>{relation.target_id}</dd>{Object.entries(relation.properties).map(([key, value]) => <div key={key}><dt>{key === 'rating' ? '评分' : key === 'timestamp' ? '评分时间戳' : key}</dt><dd>{String(value)}</dd></div>)}<dt>来源</dt><dd>{relation.source}</dd></dl><details><summary>完整关系属性</summary><pre>{JSON.stringify(relation, null, 2)}</pre></details></section>}
          {detail ? <><h4 className="detail-node-title">{String(detail.node.properties.title || detail.node.properties.name || `用户 ${detail.node.properties.user_id}`)}</h4><strong>{detail.node.id}</strong>
            <dl className="entity-attributes">{Object.entries(detail.node.properties).filter(([key]) => ['gender', 'age', 'occupation', 'zip', 'genres', 'training_active'].includes(key)).map(([key, value]) => <div key={key}><dt>{{ gender: '性别编码', age: '年龄段编码', occupation: '职业编码', zip: '邮编', genres: '电影类型', training_active: '训练期有评分' }[key]}</dt><dd>{Array.isArray(value) ? value.join(' · ') : typeof value === 'boolean' ? value ? '是' : '否' : String(value)}</dd></div>)}<dt>来源</dt><dd>{detail.node.source}</dd><dt>训练截止时间</dt><dd>{detail.node.training_cutoff}</dd><dt>图谱版本</dt><dd>{detail.node.graph_version}</dd><dt>事实类型</dt><dd>清洗后的原始数据事实</dd></dl>
            <button className="expand-centered-node" onClick={() => { setViewMode('related'); void locate(detail.node.id) }}>以此节点为中心展开</button>
            {detail.node.properties.training_active === false && <p className="cold-start-note">无训练期评分。节点已保留，不能从中推断已观测喜好。</p>}
            <details><summary>完整节点属性与来源</summary><pre>{JSON.stringify(detail.node, null, 2)}</pre></details>
            <p>共 {detail.total_relations.toLocaleString()} 条关联；当前 {detail.total_relations ? detail.offset + 1 : 0}–{detail.next_offset}。所有关联均可翻页查看。</p>
            <div className="graph-relation-pages"><button disabled={!detail.offset || detailLoading} onClick={() => void locate(detail.node.id, Math.max(0, detail.offset - 50))}>上一页关联</button><button disabled={detail.eof || detailLoading} onClick={() => void locate(detail.node.id, detail.next_offset)}>下一页关联</button></div>
            <ul className="graph-relations">{detail.relations.map(item => {
              const other = item.source_id === detail.node.id ? item.target_id : item.source_id
              return <li key={item.id}><button onClick={() => void locate(other)}>{other} · {names.get(other)}</button><small>{item.kind === 'rated' ? `评分 ${item.properties.rating} · ${new Date(Number(item.properties.timestamp) * 1000).toLocaleDateString()}` : '属于该电影类型'}</small><button className="relation-inspect" onClick={() => setRelation(item)}>关系详情</button></li>
            })}</ul>
          </> : !detailLoading && <p>点击图中任意节点，或输入用户 ID、电影 ID 和类型定位。所有清洗后的用户和电影均可查找，包括无训练期评分的节点。</p>}
        </aside>
      </div>
      {initial.query?.results.filter(result => result.subgraph).map(result => <details className="community-preview" key={result.algorithm}><summary>{result.algorithm} · 最近社区结果</summary><p>此处仅列代表电影，完整图谱始终保留上方全部节点。</p>{result.subgraph!.movie_ids.map(movieId => <button key={movieId} onClick={() => void locate(`movie:${movieId}`)}>电影 {movieId}</button>)}</details>)}
    </>}
  </div>
}
