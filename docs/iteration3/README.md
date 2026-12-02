# 迭代三：知识图谱、推荐、电影社区和链接分析

本轮代码基于远程 `迭代二` 分支提交 `3ed40716eda83397ff04e4e30615941b86450f5f`，沿用 MovieLens 插件、通用工作流、会话文件与 LLM 结果解读。

## Windows 原生运行

需要 Python 3.11+、uv、Node.js 22.12+、pnpm。迭代三图谱构建与六种算法使用 Python、NumPy、SciPy 和 scikit-learn，可直接在 Windows 运行。首次准备迭代一产物时，Windows 通过 WSL 的 `Ubuntu-24.04`（Java 11+、Python 3）执行真实 Hadoop Streaming 本地 MapReduce；可设置 `FREUD_WSL_DISTRO` 指定发行版。Hadoop jar 与配置只下载到项目 `.runtime/hadoop`，不修改虚拟机系统配置。已有有效产物时直接复用。

PowerShell 在仓库目录执行：

```powershell
.\Start-Iteration3.ps1 -DataRoot C:\MovieLensData
```

脚本安装依赖、准备并验证清洗/六种模型/知识图谱与默认查询、构建网页并启动服务。首次完整训练需要数分钟；后续启动校验 `prepared.json` 后复用。可用 `-SkipBuild` 跳过已完成的网页构建，`-SkipPrepare` 跳过前置准备。也可单独准备：

```powershell
uv run --extra movielens python tools/setup_hadoop.py
uv run --extra movielens python tools/prepare_iteration3.py --data-root C:\MovieLensData
```

准备脚本保存真实版本 ID、通过验证的用户/电影样例及各任务验证结果到数据目录 `prepared.json`；文件和大型产物不提交 Git。原始 `.dat` 更新后旧预置不再自动挂载，应重新准备。可以使用 `--force` 重跑整个流程。手动启动：

全用户版本升级会复用原清洗报告，重新训练六种模型并重建全实体图谱，再检查三个分析任务的用户 ID 集合是否覆盖 100% 清洗用户。旧对话若仍引用同一清洗版本的旧画像，新任务及图谱浏览自动沿用新的全用户产物；旧报告和结果文件保持原版本。不同清洗版本不自动替换。

```powershell
uv sync --extra movielens
Set-Location web
pnpm install --frozen-lockfile
pnpm build
Set-Location ..
$env:MOVIELENS_ROOT = 'C:\MovieLensData'
uv run --extra movielens freud-web
```

浏览器访问 `http://127.0.0.1:8875/`。网页、模型查询与图算法在 Windows 运行；只有第一轮 Hadoop 清洗通过 WSL 执行，不需要 Bubblewrap。通用编程助手的 Linux Shell 隔离能力不在本轮 Windows 支持范围内。

数据目录：

```text
C:\MovieLensData\
  ml-1m\ml-1m\users.dat、movies.dat、ratings.dat、README
  governance-runs\<迭代一ID>\report.json、cleaned\*.dat
  analysis-runs\<迭代二ID>\registry.json、models\、profiles.json、clusters\、reductions\
  graph-runs\<图谱ID>\registry.json、graph.json、evaluation.json、queries\
```

原始压缩包 `ml-1m.zip` 始终由用户保留；文件栏只读取原始 `.dat` 和 README，不覆盖、删除或重写原件。

## 页面操作

1. 准备完成后，新对话直接使用已校验的默认产物，可立即选择任意任务。任务描述、用户/电影 ID、训练参数和前置版本 ID 自动填写且可修改。「查询分析结果」还提供分类、聚类、降维三组可编辑样例。重新清洗/训练后，同一对话优先使用其新版本；图谱不匹配时须重新构建。
2. 看到校验通过后，打开右侧「知识图谱」。浏览器分页加载全部节点与关系。默认「关联视图」采用用户在左、电影居中分两列、类型在右的布局，保留点阵背景、节点名称、连线与可读属性栏；初始展示 5 位活跃用户及最多 48 部关联电影，并明确显示当前视图数量。单击节点查看属性，双击或点击「以此节点为中心展开」切换关联，连线可查看实际关系来源。「显示更多用户/电影」扩充当前视图；搜索覆盖全部节点，冷启动节点仍可定位。「全量分栏」以 Canvas 展示全部节点和关系，支持缩放、拖动与类型/评分筛选。右侧关联每页 50 条，均可翻到最后。完整图谱与当前子图可分别导出，均登记图谱版本；关联视图的显示数量不改变数据和算法覆盖范围。
3. 选择「电影推荐」，填写用户 ID。默认对照基于内容与 Item-Item；高级参数可指定 `algorithm`、`top_k`、`exclude_movie_ids`、`exclude_genres`，以及 Item-Item 的 `parameters.neighbors`。
4. 选择「电影社区」，可填目标 MovieID 或 `community_id`，高级参数 `{"parameters":{"clusters":8}}`。默认对照节点类型相似度 K-Means 和凝聚式层次聚类。右侧图谱浏览器展示最近一次社区结果的代表子图。
5. 选择「链接分析」，默认比较 PageRank 与有限步惰性随机游走。可指定一个电影、一个用户或一个类型主题作为种子，例如 `{"topic":"Drama","top_k":10}`。
6. 在原对话追问。配置兼容 OpenAI Chat Completions API 的 `config.json` 或 `LLM_API_KEY`、`LLM_MODEL`、`LLM_API_BASE` 后，LLM 参与所有任务的需求理解和参数规划，再解读本地算法产出的真实证据并回答追问。表单值优先；LLM 不能改写算法结果。没有模型时仍能用表单/高级参数运行本地算法。所有结果和追问沿用现有独立会话文件存储。PackyAPI 配置 `api_base=https://www.packyapi.com/v1`、`model=deepseek-flash`；密钥仅保存在被 Git 忽略的本机 `config.json`，不要提交。

命令行构建：

```powershell
uv run --extra movielens freud-graph-build --iteration1-run C:\MovieLensData\governance-runs\<ID> --iteration2-run C:\MovieLensData\analysis-runs\<ID> --output C:\MovieLensData\graph-runs
```

## 实现与算法口径

| 任务 | 两种独立工具 | 输入与计算 |
| --- | --- | --- |
| 推荐 | `recommend_content`、`recommend_item_item` | 内容推荐使用高分历史的类型偏好余弦；协同过滤使用训练期用户评分列向量的电影间余弦，对高分历史邻居加权 |
| 图挖掘 | `community_kmeans`、`community_agglomerative` | 同一电影类型相似图投影；以类型余弦嵌入做节点相似度聚类，分别使用 K-Means 与 average-linkage 凝聚层次聚类 |
| 链接分析 | `link_pagerank`、`link_random_walk` | 同一无向加权电影投影，分别计算带跳转的稳态 PageRank 和指定步数的惰性随机游走分布 |

电影投影包含清洗后的全部电影，包括无训练期评分但有类型元数据的电影；类型向量按 L2 归一化，以每个节点最相似的 20 个邻居构造边，再做对称化。孤立节点不添加虚假边。PageRank 默认 alpha=0.85、L1 容差 1e-10、最大迭代 200；随机游走默认 30 步，每步以 0.5 概率停留原地。后者是有限步访问概率，不声称达到稳态。参数、耗时、迭代次数、残差和分数和均保存在结果中。

推荐排除训练期所有已评分电影，支持额外排除条件；候选不足时明确标记，零候选返回错误。每项推荐返回真实训练评分关系 ID、历史电影、评分与时间、相似度，以及图谱路径。Item-Item 同时返回共同评分用户样例。分数不是 1–5 星评分。

推荐与用户种子的链接分析接受全部清洗用户。用户没有训练期高分历史时，推荐使用训练期全体评分的贝叶斯平滑均分，先验权重为 20，标注 `cold_start=true`、`personalized=false`，两种推荐算法此时共用后备策略，不伪造个人路径；链接分析用该全体先验作初始种子并标明限制。历史充足时继续执行原有两种独立算法。

社区记录模块度、跨社区边权比例、轮廓系数、群体数、电影数、边数与代表电影；轮廓系数最多抽样 2,000 个节点，随机种子固定。网络分数不等于电影质量，群体摘要不构成真实类别或因果解释。

推荐评价使用独立 `evaluation.json` 的验证、测试标签，图构造器不把这些评分写入实体关系；Precision@K、Recall@K、NDCG@K 按 UserID 排序的前 100 位符合条件用户计算，同时登记候选覆盖率和无法预测人数。分母保留训练期图谱未覆盖的相关电影，避免通过删除冷启动候选抬高分数。两种算法使用固定参数，没有依据测试指标选型；不是全量实验。新排除条件不改变登记的默认策略评价。

## 图谱版本与可信边界

- 构建前核验第一轮清洗文件 SHA-256、数据版本、T1/T2，与第二轮登记输入逐字段一致。
- 要求第二轮分类、聚类、降维六种算法的模型/结果文件存在，并检查训练截止，保留源文件哈希。
- 用户、电影、类型实体和评分/类型关系均有来源、版本、训练截止与事实/派生标识。用户画像、群体、降维作为带版本的派生属性保存。
- 全部清洗用户和电影进入图谱，覆盖率为 100%，无训练评分的节点标记 `training_active=false`；被清洗规则隔离的无效/冲突记录不作为可信实体恢复。静态用户属性与电影类型没有历史生效时间，明确采用训练期可用快照假设，不能证明现实真实性。评分关系仍严格截止 T1。
- 构建后检查孤立引用、重复实体和越过 T1 的评分；未成功构建或版本不匹配时三个图任务拒绝执行。
- 每次查询登记独立结果文件，记录图谱版本、参数、结果版本与资源开销；资源当前仅测耗时，不宣称测得完整进程峰值内存。
- 右侧文件栏只有四个白名单文件，100 行分页、ISO-8859-1 解码、只读访问，拒绝路径穿越。

## 示例视频对照

已按时间顺序检查本地 `迭代三demo.mp4`（97.22 秒）的画面与字幕，抽取时间覆盖 0–96 秒，每两秒一帧。对应实现：

| 时间 | 视频内容 | 本轮实现 |
| --- | --- | --- |
| 0–6 秒 | 新会话、任务入口、右侧原始数据 | 任务卡片、会话栏和可关闭的数据文件栏 |
| 6–28 秒 | 图谱浏览、用户定位、属性及关系来源 | 独立图谱浏览器、三类节点、关系点选、展开邻接 |
| 28–60 秒 | 两种推荐排序、指标、图谱路径 | 两种推荐工具、留出评价、逐条推荐路径 |
| 60–84 秒 | 两种社区、代表电影、子图与指标 | K-Means/层次聚类、代表性子图、模块度与轮廓系数 |
| 84–97 秒 | PageRank/随机游走排序及解释 | 双算法排序、参数、迭代诊断与含义说明 |

算法采用迭代三需求文档列举的标准方法。对应课程 PPT 尚未提供，因此不能宣称已逐页核对课程范围。

## 验证

```powershell
uv run --extra movielens python -m unittest tests.test_graph tests.test_full_population tests.test_prepared -v
Set-Location web
pnpm type
pnpm build
```

专项测试使用真实训练的小型数据验证六种算法、训练期边界、哈希不匹配拒绝、无效输入、文件白名单、图谱资源和会话结果持久化。它们不是 MovieLens 1M 全量实验报告。
