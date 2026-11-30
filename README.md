# 疾病与手术智能编码系统

基于湖北编码库的临床编码检索与医保精确映射。Python 3.11/3.12、FastAPI、SQLite、Milvus Lite/Server、中文 BM25、RRF、BGE-M3、BGE Reranker、OpenAI 兼容 LLM、Gradio。模型默认通过外部 HTTP 服务调用，无须下载大模型权重。

## Windows 从零启动

在项目目录执行（推荐 Python 3.12，独立虚拟环境，不继承其他环境的原生库）：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

编辑 `.env`，将 `ADMIN_API_KEY` 改为自己的管理密钥。可另外设置普通 `API_KEY`。首次不启用 LLM 也可检索。不要将密钥提交到 Git。

```powershell
# 终端一：自动载入 .env，启动 API
.\start_api.ps1
```

若本机策略禁止脚本，可在当前 PowerShell 会话执行 `Set-ExecutionPolicy -Scope Process Bypass`，或手动设置环境变量后执行 `.\.venv\Scripts\python.exe -m tools.run_api`。配置中的 API 默认绑定 `127.0.0.1:8006`，通过 `API_HOST` / `API_PORT` 可覆盖。

```powershell
# 终端二：CLI 通过运行中的 API 导入，不直接打开 Lite 数据库
$env:ADMIN_API_KEY='与 .env 中的值一致'
.\.venv\Scripts\python.exe -m tools.import_excel 'data/湖北2.0版ICD编码库（完整库+映射表）.xlsx' --version 湖北2.0
.\.venv\Scripts\python.exe -m tools.build_database --version 湖北2.0
# 若设置普通 API_KEY，在此终端也须设置
.\.venv\Scripts\python.exe -m tools.validate_database
.\start_ui.ps1
```

打开 API 文档 [http://127.0.0.1:8006/docs](http://127.0.0.1:8006/docs) 和测试页面 [http://127.0.0.1:17860](http://127.0.0.1:17860)。在页面输入“2型糖尿病伴肾脏并发症”或“腹腔镜胆囊切除术”，选择类型，点击编码推荐。BM25 与倒排索引在 API 启动时预建，查询不建索引。未配置 LLM 时关闭 LLM，查看候选及待审核状态；配置 LLM 后再启用完整推荐。

## Linux 从零启动

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env
# 编辑 .env 后，在终端一运行
bash start_api.sh
```

另一个终端：

```bash
set -a
source .env
set +a
.venv/bin/python -m tools.import_excel 'data/湖北2.0版ICD编码库（完整库+映射表）.xlsx' --version 湖北2.0
.venv/bin/python -m tools.build_database --version 湖北2.0
.venv/bin/python -m tools.validate_database
bash start_ui.sh
```

## 模型与配置

将 `config/config.example.yaml` 复制为 `config/config.yaml`，填写模型及 Milvus 参数，使用环境变量提供密钥。所有相对路径相对于项目根目录，`ICD_CONFIG` 可指向另一份 YAML。修改配置后重启 API 进程。

默认已填入提供的两个服务：

| 能力 | 地址 | 模型 |
|---|---|---|
| Embedding | `http://172.16.40.32:8001/v1` | `BW-Med-bge-m3` |
| Reranker | `http://172.16.40.32:8102/v1/rerank` | `BW-Med-bge-reranker-v2-m3` |
| LLM | `https://llm-jg8oag6vupspbc89.cn-beijing.maas.aliyuncs.com/compatible-mode/v1` | `qwen3.8-27b` |

密钥分别直接填写 `embedding.api_key`、`reranker.api_key`、`llm.api_key`，留空表示不发送认证头。模型名称使用各节的 `model`，地址使用 `base_url`；HTTP 超时、重试、批大小也在同一节修改。HTTP 客户端关闭环境代理继承，适合内网服务。Embedding 适配器接受 OpenAI 的 `data[index,embedding]`；Reranker 独立适配 `results[index,relevance_score]`，其 base_url 填写完整端点。其他厂商若响应不同，应增加适配器。

直接编辑 YAML 示例（密钥换成实际值，不需要修改 `.env`）：

```yaml
llm:
  provider: openai_compatible
  base_url: https://llm-jg8oag6vupspbc89.cn-beijing.maas.aliyuncs.com/compatible-mode/v1
  model: qwen3.8-27b
  api_key: "在此填写有效密钥"
embedding:
  provider: openai_compatible
  base_url: http://172.16.40.32:8001/v1
  model: BW-Med-bge-m3
  api_key: ""
reranker:
  provider: http
  base_url: http://172.16.40.32:8102/v1/rerank
  model: BW-Med-bge-reranker-v2-m3
  api_key: ""
```

直接填写的 YAML 值不会被同名环境变量或旧 `.env` 中的模型设置覆盖。仅当你主动把某字段写成 `${VARIABLE}` 时，才读取环境变量；这种可选写法继续兼容 LLM_* / LOCAL_* 别名。`.env` 默认仅用于 API 管理鉴权等运行设置，API 自身不自动加载它。密钥必须是真实有效值。

LLM 请求按 OpenAI 兼容格式配置：`response_format` 填写对象，例如 `{type: json_object}` 或 `{type: json_schema}`；后者未填写 schema 时由程序自动生成批量编码 Schema。text 使用 `{type: text}`，新配置的 null 表示不发送格式约束。即使选择 text/null，医学编码提示词仍要求 JSON，程序仍执行候选和证据校验，无法解析时返回待审核候选。

厂商扩展参数统一写在 `llm.extra_body`，与 OpenAI SDK 参数结构一致，例如 `extra_body: {enable_thinking: false}`；发送 HTTP 时展开到请求体顶层，不会把 extra_body 作为嵌套字段发送。其他服务可直接填写 `extra_body.chat_template_kwargs.enable_thinking` 等所需结构。标准 model/messages/temperature/max_tokens/response_format 由对应顶层字段控制。思考参数和回复格式能否组合取决于具体服务。旧 structured_output、enable_thinking、thinking_parameter、model_params 继续兼容，但新配置无需填写这些重复开关。参考 [千问思考模式](https://platform.qianwenai.com/docs/developer-guides/text-generation/thinking)、[千问结构化输出](https://help.aliyun.com/zh/model-studio/qwen-structured-output)。

每个编码请求在检索后最多调用一次 LLM，JSON 无效、超时或服务异常也不自动追加 LLM 请求。Embedding / Reranker 继续按各自 max_retries 配置重试；LLM 的历史 max_retries 字段保留兼容但不用于批量选码。额外参数填入 llm.extra_body，允许任意嵌套厂商参数。未配置的服务会明确报告 model_not_configured，不会伪造模型成功。

本地模型可执行 `pip install -r requirements-local-models.txt`，将 `embedding.provider` / `reranker.provider` 改为 `local`，`model` 改为已下载的完整模型目录。Embedding 使用 SentenceTransformer，Reranker 使用 CrossEncoder；本地权重不会放进应用镜像。离线环境必须准备完整模型快照。

## 数据契约与来源

Excel 自动定位表头，读取四张中文工作表。完整库与新增跨版本映射分别存储：

- `records`：临床原始编码、名称、附加码、医保码及名称、备注、类型、版本、稳定内容 ID。
- `origins`：原文件路径、文件 SHA256、工作表及 Excel 行号；完全相同记录去重但保留所有来源。
- `version_maps`：新增编码到 2.0 疾病/3.0 手术版本的独立转换记录，不参与医保映射。
- `manifests`：发布的向量代次、模型指纹、数据指纹、维度和记录数。
- `tasks`：后台导入、构建状态与结果；进程重启将未结束任务标为 interrupted。

所有编码都以 TEXT 保存。保留字符编码中的前导零、后缀及组合码；明确数字格式按原格式恢复。无可靠格式的 General 数值型编码拒绝导入，不猜测补零。导入失败时整个事务不提交；报告给出表、行和失败原因。

提供的工作簿存在主编码为空但附加码有值的行。默认 `data.missing_primary_code: use_additional_code` 使用附加码作为可检索标识，同时保存 `raw_clinical_code` 原值、`additional_code` 与 `code_field: additional_code`，报告逐行警告。此类记录不能自动确认，推荐强制 need_review。若希望严格禁止该兼容方式，改为 `reject`，修复 Excel 后重新导入。Excel 原文件不会被修改。

导入模式：默认 incremental 更新当前文件的来源行，保留其他文件；同文件重复执行幂等。`--mode replace` 在成功解析后全量替换该来源版本，其他版本不受影响。同一类型、版本、编码有不同内容时保存多个 variant，精确查询返回全部，推荐及映射不会静默选中一个。医保映射缺失返回 missing，冲突返回 conflict，不使用语义相似度推断医保码。

## 检索与推荐

1. 保留原文及语义限定，规范化文本用于检索。可配置同义词和 jieba 用户词典。
2. 检索前仅执行本地规则切分，不调用 LLM。开启 LLM 时，逗号可作为额外检索窗口，但参考组保留完整父段落和原文语境，不把检索窗口直接视为确诊目标；auto 同时收集疾病和手术参考。关闭 LLM 时保留原有规则切分及术式词类型判断。
3. API 启动时为已有的类型/版本预建 BM25Plus（delta=0）、关键词倒排索引、名称索引及临床编码前缀树。查询仅对倒排/精确命中的文档调用 get_batch_scores，不使用 get_scores 全库评分；编码前缀树保留前导零、后缀、组合码及边界。BM25 与 Milvus Dense 通过复用线程池并行召回，按稳定记录 ID 做 RRF 融合。
4. 唯一且无歧义的精确查询直接映射。其他片段在 Rerank 后最多保留 30 条，疾病与手术共享名额。全文与片段候选按记录 ID 去重，疾病与手术按各自排名轮流取，最多 40 条作为独立全文池送给 LLM。每条结果展示前 top_k 项。分数只用于排序，不能解释为准确率。模型未覆盖的独立原文段落返回待审核候选，不追加选码调用。
5. LLM 输出的 reference_id 必须属于本次参考，类型与该组一致，candidate_id 必须是对应组可选的请求内短 ID，后端还原为稳定记录 ID 并校验对应片段的原文证据；医保字段不发送给 LLM，标准名称与医保映射由结构化库读取。提示词位于 app/prompts/coding_prompt.py 的 SYSTEM，联合选码位于 app/services/llm.py 的 decide_many。
6. 否定、疑似、既往、计划等外层状态不影响术语匹配。编码限定不明、来源冲突、映射缺失、服务降级等会触发 need_review。默认规则偏保守，可在 `services/rules.py` 增补业务规则。它不是完整编码规范或医学合理性质控。
7. 每个返回候选均附带 `insurance.code`、`insurance.name`、`insurance.mapping_status`，由该候选的稳定记录 ID 在 SQLite 中精确查询，关闭 LLM 也可查看。`mapping_sources` 提供来源，`clinical_conflict` / `mapping_variants` 展示冲突；映射缺失或冲突不猜测补码。Gradio 候选表同步显示医保编码、名称及映射状态。
8. 候选映射仅在组装返回结果时附加，不进入 Embedding、Reranker 或 LLM 的候选输入。LLM 仍只选择临床编码，最终结果再从数据库精确读取标准名称和医保映射。
9. 关闭 LLM 时，普通名称输入的顶层结果仍保持待审核、`clinical: null` 和 `insurance.mapping_status: not_selected`，候选的医保映射可直接查看；显式临床编码命中时可展示最终映射，但仍标 need_review。`return_candidates: false` 可关闭候选输出。

Embedding 输入仅包含临床名称和附加信息，医保字段不进入语义向量。实际向量维度从服务返回值读取，同时校验配置、每个向量、Milvus Schema，不能沿用不同模型的旧索引。同名模型升级权重后应修改 `embedding.revision` 并重建。`retrieval.minimum_reranker_score` 默认 0.1，低于该阈值的选择强制待审核；该值适用于当前服务的分数尺度，更换原始 logit 分数服务时须重新校准或设 null。

## 向量库与并发

默认 Milvus Lite 3.x 文件型库（目录型持久化实现，路径仍可取 `.db`）。本项目锁定 PyMilvus 3.0.2 / Lite 3.2.2，使用显式 FLAT 索引，避免不同部署的 AUTOINDEX 行为差异。不要将历史 2.x Lite 文件直接交给 3.x；保留原文件，使用新路径重建。官方说明：[Milvus Lite](https://milvus.io/docs/milvus_lite.md)。

API 使用一个进程并复用连接；UI、导入 CLI 和重建 CLI 均通过 API，不直接竞争 Lite 文件。并发编码请求使用读锁；数据导入/重建采用独占写入，期间相关查询等待，健康检查和任务状态查询仍可用。需要高并发或大规模在线重建时应改为远程 Milvus 并扩展任务队列和跨进程锁，当前不能直接增加 workers。

重建采用新集合分代构建，写完并核对数量后发布；失败不替换旧代。incremental 模式会跳过未变化数据集，模型未变时复用旧代中同 ID 的向量，仅调用模型编码新增/变化记录，并在新代中剔除删除记录。`--full` 强制重新编码。原始数据、模型 URL/名称/维度或相似度配置变化时旧索引标 stale，禁止使用陈旧向量。

远程配置示例：

```yaml
milvus:
  mode: remote
  local_path: data/milvus_icd.db
  remote:
    uri: http://milvus-host:19530
    token: "在此填写 token，不需要认证时留空"
    user: ""
    password: ""
    db_name: default
    secure: false
    timeout: 10
  collection_prefix: icd
  metric_type: COSINE
```

本地模式在同一配置节设置 `mode: local`，使用 `local_path` 指定持久化路径；远程模式设置 `mode: remote`，使用 `remote.uri` 指定服务地址、`token` 或 `user/password` 设置认证、`db_name` 设置数据库、`secure` 设置 TLS、`timeout` 设置连接超时。远程连接参数直接传给 MilvusClient。远程使用与客户端兼容的 Milvus Server；切换后须重建并核对数量。

## API

普通接口可配置 `X-API-Key`；管理接口必须配置独立 `ADMIN_API_KEY` 并使用 `X-Admin-Key`，未设置时管理接口禁用。health 为无认证存活探针。请求校验错误不回显病历或密钥。

| 接口 | 功能 |
|---|---|
| `POST /api/v1/coding/recommend` | 单次、多目标推荐 |
| `POST /api/v1/coding/search` | 混合召回，可重排，不调用 LLM |
| `POST /api/v1/coding/batch` | 有数量上限、逐条失败隔离 |
| `GET /api/v1/coding/{kind}/{code}?source_version=...` | 临床精确查询和原始医保映射 |
| `POST /api/v1/data/import` | 路径受限的后台导入，返回任务 ID |
| `POST /api/v1/data/rebuild` | 后台索引构建，返回任务 ID |
| `GET /api/v1/data/tasks/{id}` | queued/running/completed/failed/interrupted |
| `GET /api/v1/data/statistics` | 库数量、冲突、实际向量数量和状态 |
| `GET /api/v1/data/version-mapping/{kind}/{code}` | 显式跨版本转换，需 source_version / target_version |
| `GET /api/v1/models/status` | 真正调用三个服务检测能力 |
| `GET /api/v1/health` | API 与元数据存活 |

PowerShell 请求示例：

```powershell
$body = @{text='腹腔镜胆囊切除术';coding_type='procedure';top_k=5;enable_rerank=$true;enable_llm=$false;debug=$true} | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8006/api/v1/coding/recommend -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($body))
```

若启用普通鉴权，加 `-Headers @{'X-API-Key'=$env:API_KEY}`。状态至少区分 recommended、need_review、no_match；不可恢复异常返回标准 `error.code/message`。可恢复模型失败返回 HTTP 200、顶层 degraded 和明确 warnings，不掩盖依赖失败。`GET models/status` 不是只检查配置值，LLM 未配置会显示 unavailable。

## 日志

Gradio 页面展示请求阶段、独立检索参考及每条结果映射的耗时。BM25/向量是并行分支，不能直接相加；一次性 LLM 只在请求层计时，不在每条结果中重复。debug=true 增加 retrievals 明细和结果 retrieval_reference_id 关联；timings.targets_total_ms 目前表示检索与映射合计，不含全局 llm_ms。BM25 建索引已移到启动/数据更新日志中，查询耗时不再包含它。优化结果和新计时口径见 `docs/检索与LLM优化说明.md`，历史基线见 `docs/耗时分析.md`。

`logs/app.jsonl` 按天轮转，保留天数可配。统一 request_id 与阶段计时覆盖文本处理、Embedding、关键词、向量、重排、LLM、映射和总耗时。访问日志只记路由模板，不记原始 URL 编码值、病历、请求体或认证头。debug 响应向调用者返回分数及耗时，不把原文写入日志。任务 ID 用于串联后台操作。

LLM 完整输入/原始输出日志由 `llm.request_logging` 单独控制，默认关闭；启用后默认写入 `logs/llm_io.jsonl`，不混入普通应用日志。示例（合并到现有 llm 配置节）：

```yaml
llm:
  provider: openai_compatible
  response_format:
    type: json_object
  extra_body:
    enable_thinking: false
  request_logging:
    enabled: true
    save_input: true
    save_output: true
    path: logs/llm_io.jsonl
    retention_days: 14
```

save_input 保存实际发出的请求体，包括系统提示词、原文、临床检索参考与模型参数；save_output 保存模型服务完整 HTTP 响应文本，包括实际返回的 content、reasoning_content、usage 等，也保留 HTTP 错误或无法解析的响应。记录在解析与业务校验之前发生，以 request_id / call_id 关联。原文及检索内容不会自动脱敏；HTTP 认证头不记录，已知 API Key 与凭据字段会遮盖，因此含凭据的响应与原始字节可能存在脱敏差异。超时无响应时仅记录错误码，不伪造输出。

日志按日轮转，保留份数由 retention_days 指定；相对路径从项目根目录解析。日志写入失败只在 app.jsonl 记 llm_io_log_failed 元数据，不把请求内容打印到 stderr，也不影响选码或触发额外模型调用。修改配置后重启 API。详细示例见 `docs/LLM请求与日志配置.md`。

布尔开关统一填写 true 或 false，例如 `enabled: true`；`ture` 是拼写错误。启动前可执行 `.\.venv\Scripts\python.exe -m tools.run_api --check-config`，成功显示 Configuration OK。启动校验失败时会显示字段路径及填写提示，不回显配置中的密钥。

## Docker Desktop / Linux Docker Engine

```bash
cp .env.example .env
# 设置 ADMIN_API_KEY，填写模型配置；数据目录放入原始 Excel
docker compose up --build -d --wait
docker compose logs -f api
# 在 API 容器内运行 HTTP CLI，仍由单一服务进程写库
docker compose exec api python -m tools.import_excel 'data/湖北2.0版ICD编码库（完整库+映射表）.xlsx'
docker compose exec api python -m tools.build_database
docker compose exec api python -m tools.validate_database
```

Windows 使用 `Copy-Item .env.example .env`。API/UI 两个容器，只有 API 挂载并访问数据库；data/logs 持久化，config/models 只读挂载。单 API worker、健康检查、依赖启动和 restart 策略已配置。删除/重建容器保留宿主机目录。

当前两个内网模型地址无需改成容器 localhost。若模型运行在宿主机，用 `host.docker.internal`；已提供 Linux host-gateway 映射。应用镜像不携带模型权重，GPU 模型可独立部署。API 容器内的 127.0.0.1 仅用于存活探针。

离线环境：在同 OS/架构的联网机器用 `pip download -r requirements.txt -d wheels` 下载依赖，离线执行 `pip install --no-index --find-links wheels -r requirements.txt`。Docker 镜像在联网机器构建后 `docker save`，目标机器 `docker load`，再执行 `docker compose up -d --no-build`。无需外网下载模型，但仍须能访问配置的内网模型服务。

## 测试及验收

```powershell
.\.venv\Scripts\python.exe -m pytest -q
# 真实模型接口测试
$env:RUN_MODEL_INTEGRATION='1'
$env:RUN_MILVUS_INTEGRATION='1'
.\.venv\Scripts\python.exe -m pytest -q tests/test_integration.py
# 完整真实 Excel -> 向量索引 -> 重排 -> API，执行前停止 API，避免 Lite 多进程访问
.\.venv\Scripts\python.exe -m tools.acceptance
```

Linux 使用 `RUN_MODEL_INTEGRATION=1 RUN_MILVUS_INTEGRATION=1 .venv/bin/python -m pytest -q tests/test_integration.py`。Docker 测试额外设置 `RUN_DOCKER_INTEGRATION=1`，会真实 build/up 并留下服务便于检查，应在独立测试环境执行。默认单元测试使用 HTTP Mock 和内存向量适配器，不下载模型。

测试覆盖 Excel 表头/双库/编码格式/空值/冲突/幂等/事务、精确医保映射、跨版本隔离、BM25、RRF、向量 Schema 与过期检测、重建失败回滚、Reranker、LLM JSON 与候选/证据校验、否定语境、API 鉴权/后台任务/批量隔离/重启恢复。真实验证结果见 `docs/验收记录.md`；未运行的依赖检查不会列为通过。

## 排查

- `WinError 10013`、回环超时：先检查进程监听、端口转发及网络权限，分别测试模型地址与健康接口，不要直接改防火墙或停用户进程。
- 导入接口 404：检查目标 `/openapi.json` 是否包含 `/api/v1/data/import`。本机 8005 被模型服务占用，本工程默认改用 8006；CLI 和页面默认跟随 `api.host/port`，若曾设置 `API_BASE_URL` 则须同步修改。Docker 对外也映射 8006，容器内部仍使用 8005。
- Milvus 协议字段不一致：检查 PyMilvus/Lite 版本，按本项目 requirements 创建干净 venv，避免继承历史 Conda 包。原生库崩溃不能靠 Python 异常处理恢复，可改用 Docker/Linux 或远程 Milvus。
- `index_missing` / `index_stale` / Schema 不符：先导入，再重建；模型变化必须重建，不能伪造维度。
- 导入失败：看任务 result.failures 的工作表、行号，数字格式不明时在原始数据副本中修复为准确文本后重试。
- `task_busy`：已有写入任务，等待任务结束；重启中断的任务需主动重试。
- `model_not_configured` / 401 / 超时：检查 `config/config.yaml` 中的 base_url、model、api_key、内网路由和超时；查看 models/status 的真实调用结果。只有字段主动使用 `${VARIABLE}` 时才检查对应环境变量。
- `need_review`：查看 reason、warnings、variants 与 sources，不能视作自动确认病案编码。

正式使用前需编码员审核与临床验证；当前不包含经验证的主诊断选择、DRG/DIP 或完整编码规范规则。

BM25 启动时按类型/版本各构建一个内存索引，后续查询复用。导入成功后在数据写锁内仅刷新内容发生变化的数据集；重复导入不重复构建。若刷新失败则失效该版本快照并报告任务失败，避免继续提供旧 BM25 记录。直接修改 SQLite 不属于支持的更新入口，应使用导入 API。

页面监听地址在 config/config.yaml 的 ui.host / ui.port 配置，当前默认 127.0.0.1:17860。显式设置 GRADIO_SERVER_NAME / GRADIO_SERVER_PORT 时优先使用环境变量。Docker 对外映射 17860，UI 容器内部仍为 7860。
