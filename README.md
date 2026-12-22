# Text-to-ICD 疾病与手术智能编码系统

这是一个面向临床文本的疾病与手术智能编码及医保精确映射系统，集成**规则精确直通**、**BM25 与向量混合检索**以及**大模型批量选码**能力。

支持在页面或接口中输入一段包含一个或多个诊断、手术及操作的临床文本，自动识别类型并返回标准临床编码、医保对应码、选码理由与连续原文依据，辅助编码人员高效复核。

本地入口：启动服务后打开 [Gradio 页面](http://127.0.0.1:17860/) · [Swagger 接口文档](http://127.0.0.1:8006/docs) · [健康检查](http://127.0.0.1:8006/api/v1/health)。

## 目录

- [背景与价值](#背景与价值)
- [数据集说明](#数据集说明)
- [整体技术架构](#整体技术架构)
- [数据预处理逻辑](#数据预处理逻辑)
- [向量库入库逻辑](#向量库入库逻辑)
- [RAG 检索与编码匹配流程](#rag-检索与编码匹配流程)
- [核心模块说明](#核心模块说明)
- [快速启动](#快速启动)
- [效果说明](#效果说明)
- [引用与声明](#引用与声明)

## 背景与价值

在医院病案首页编码与 DRG/DIP 医保结算场景中，传统人工编码普遍面临以下挑战：

- **词典规模大、表述差异显著**：临床口语化描述、简称与 ICD 标准诊断/手术名称之间存在明显语义鸿沟。
- **修饰限定词敏感**：部位、侧别、分型、并发症以及检验阴阳性/未做状态会直接改变最终编码，纯语义相似度易导致误选。
- **临床码与医保码需严格对齐**：不同地区/版本编码库存在一码多义、附加码、组合码及医保映射缺失/冲突等问题，不能依赖模型臆测医保码。

本系统通过**「确定性规则前置 + 混合召回重排 + LLM 受限选码 + 原文证据核验 + 数据库精确映射」**的工程方案，在保障编码覆盖率与语义匹配能力的同时，将高风险或证据不足的结果显式降级为人工待审核（`need_review`），兼顾效率与合规可审计性。

### 核心特性

- **疾病与手术双库统一处理**：单次输入支持混合诊断与手术操作，自动识别编码类型（`disease` / `procedure`）并分别召回与映射。
- **精确直通与混合检索协同**：标准名称或临床编码唯一命中时直接返回（毫秒级）；复杂/口语描述走 BM25 + Milvus 向量 + RRF 融合 + Rerank 重排。
- **保守检验结果语义校验**：识别阴性/阳性/未做状态并剔除显式冲突候选，防止模型因局部字面相似导致误选。
- **受限 LLM 选码与证据核验**：逐条校验模型引用证据是否为原文连续子串（单条失败隔离），并按疾病记录 ID 自动合并去重。
- **医保精确映射与优雅降级**：严禁语义推断医保码；外部模型不可用时自动降级为 BM25 召回并返回明确告警状态。

## 数据集说明

本系统使用的疾病（ICD-10）与手术及操作（ICD-9-CM-3）编码库及映射表来自**湖北省卫生健康委员会公开数据**。仓库内默认不存放庞大的原始 Excel 与本地索引文件（`data/` 目录已在 `.gitignore` 中忽略），使用者下载编码库后按下方规范导入即可本地构建完整检索库。

### 数据来源与版本

| 字段 | 说明 |
| --- | --- |
| 数据来源 | [湖北省卫生健康委员会开放数据](https://wjw.hubei.gov.cn/bmdt/ywdt/yzyg/202102/t20210220_3354180.shtml)（公开数据） |
| 默认版本标识 | `湖北2.0`（支持通过 `source_version` 扩展多版本） |
| 疾病编码规模 | 35,725 条记录（ICD-10 体系） |
| 手术及操作规模 | 13,664 条记录（ICD-9-CM-3 体系） |
| 合计规模 | 49,389 条记录 |
| 隐私提示 | 编码库本身为公开标准数据；使用接口测试或部署时请勿将真实患者病历提交至公共仓库 |

### 数据上传与导入规范

编码库 Excel 工作簿需包含 **4 张工作表**（系统自动识别表头，所有编码列严格按 `TEXT` 保存，防止前导零丢失）：

1. **疾病完整库**（必填表头：`诊断编码`、`诊断名称`，可选：`附加码`、`医保对应码`、`医保对应名称`、`备注`）
2. **手术完整库**（必填表头：`手术编码`、`手术名称`，可选：`附加码`、`医保对应码`、`医保对应名称`、`备注`）
3. **疾病新增跨版本映射表**（必填表头：`诊断码`、`诊断名` 及目标版本 `2.0疾病编码` / `2.0疾病名称`）
4. **手术新增跨版本映射表**（必填表头：`操作码`、`操作名` 及目标版本 `3.0编码` / `3.0名称`）

**关键校验约束**：
- 拒绝公式单元格（`data_type == 'f'`），须先导出为纯文本值。
- 数值型编码单元格缺少明确文本/补零格式时拒绝导入，避免精度丢失。
- 默认 `missing_primary_code: use_additional_code`：当主编码为空但附加码有值时，保留原始值并标记 `code_field: additional_code`，推荐时强制进入 `need_review`。
- 采用原子事务导入：任意行校验失败时整批不提交，避免部分快照污染现有数据。

### 数据目录结构

```text
data/                                         # 本地运行数据目录（默认忽略，不提交 Git）
├── source/                                   # 放置下载的编码库 Excel 工作簿
│   └── <编码库文件名>.xlsx                    # 疾病/手术完整库 + 新增跨版本映射表
├── metadata.db                               # SQLite 元数据快照（导入后自动生成）
└── milvus_icd.db                             # Milvus Lite 本地向量索引（构建后自动生成）
```

## 整体技术架构

系统采用分层解耦设计，分为 **接口接入层（API）**、**核心编排与检索层（Services）**、**存储仓储层（Repositories）** 与 **基础支撑层（Core）**，各层通过 `app/services/container.py` 的依赖容器统一装配。

```text
Text-to-ICD/
├── .gitignore                                # 忽略虚拟环境、本地数据、日志与密钥
├── README.md                                 # 项目主页文档
├── Dockerfile                                # 纯运行环境镜像（不打包业务代码与模型权重）
├── docker-compose.yml                        # API + Gradio 双服务编排（代码/配置只读挂载）
├── docker_start.sh                           # 便携式镜像构建/导出/导入/启停脚本
├── requirements.txt                          # 运行时 Python 依赖清单
├── config/
│   ├── config.example.yaml                   # 模型、检索、Milvus 与服务配置模板
│   └── pku-logo.png                          # 页面徽标图片
├── app/
│   ├── main.py                               # FastAPI 应用工厂：中间件、统一异常处理、生命周期
│   ├── api/
│   │   ├── coding.py                         # /icdcoding/* 推荐、抽取、检索、批量与精确查码
│   │   ├── recommend_response.py             # 前端精简响应投影
│   │   ├── data.py                           # /api/v1/data/* 导入、重建、任务与统计
│   │   └── health.py                         # /api/v1/health 存活检查与模型探测
│   ├── core/
│   │   ├── config.py                         # YAML 与环境变量加载
│   │   ├── errors.py                         # 统一 ServiceError 业务异常
│   │   ├── locking.py                        # 写者优先读写锁（读并发、导入独占）
│   │   ├── logging.py                        # JSONL 结构化日志与耗时追踪
│   │   └── security.py                       # X-API-Key / X-Admin-Key 分级鉴权
│   ├── models/
│   │   └── schemas.py                        # 请求体与 LLM 决策契约 Pydantic 模型
│   ├── prompts/
│   │   └── coding_prompt.py                  # LLM 选码系统提示词
│   ├── repositories/
│   │   ├── metadata.py                       # SQLite 元数据仓储
│   │   └── milvus.py                         # Milvus 向量仓储
│   └── services/
│       ├── container.py                      # 依赖容器（Services）
│       ├── coding.py                         # 核心编码编排器（7 阶段端到端流程）
│       ├── retrieval.py                      # 混合检索（精确/BM25/向量/RRF/Rerank）
│       ├── fusion.py                         # RRF 倒数排名融合算法
│       ├── mapping.py                        # 临床/医保编码映射与审核判定
│       ├── rules.py                          # 本地编码策略扩展点
│       ├── text.py                           # 文本清洗、分段、组合与证据校验
│       ├── lab_result.py                     # 检验/检查结果保守等价与冲突校验
│       ├── model_client.py                   # 公共 HTTP 模型客户端基类与批处理工具
│       ├── embedding.py                      # 向量化服务封装
│       ├── reranker.py                       # 重排序服务封装
│       ├── llm.py                            # LLM 批量选码服务封装
│       ├── llm_medical_extractor.py          # LLM 医疗术语抽取服务（独立接口保留备用）
│       ├── llm_request_log.py                # 可选 LLM 载荷审计日志（自动脱敏密钥）
│       ├── importer.py                       # Excel 编码库原子导入器
│       └── tasks.py                          # 后台单并发异步任务管理器
├── frontend/
│   ├── gradio_app.py                         # Gradio 交互演示页面
│   ├── styles.css                            # 页面样式
│   └── timings.py                            # 阶段耗时展示工具
├── tools/
│   ├── run_api.py                            # Uvicorn 服务启动入口
│   ├── import_excel.py                       # CLI 导入 Excel 编码库
│   ├── build_database.py                     # CLI 构建全量向量索引
│   ├── validate_database.py                  # CLI 校验数据库与索引完整性
│   ├── acceptance.py                         # 端到端验收脚本
│   └── benchmark_timings.py                  # 耗时基准测试脚本
├── tests/                                    # pytest 自动化回归测试套件（208 项用例）
└── docs/
    ├── Text-To-ICD.md                        # 前端联调接口说明
    └── images/
        ├── exact-match-ui.png                # 精确匹配直通界面预览
        └── llm-rag-ui.png                    # 混合检索 + LLM 选码界面预览
```

## 数据预处理逻辑

### 1. 病历文本清洗与规范化（`app/services/text.py`）
- 统一全半角符号、空白字符与标点形式，保留编码相关的 `+` / `*`、侧别、分型及检验状态词。
- 识别并剥离外层任务用语（如「还需编码」）用于检索查询，同时保留原始文本供后续连续证据核对。

### 2. 日志脱敏与隐私保护（`app/core/logging.py`、`app/services/llm_request_log.py`）
- 常规访问日志仅记录路由模板、状态码、耗时与 `request_id`，严禁写入 URL 或请求体中的原始病历文本。
- Pydantic 参数校验异常拦截后不回显原始输入值。
- 可选的 LLM 载荷审计日志内置正则与键名递归脱敏，自动将 API Key、`Bearer` 令牌、`password`、`secret` 替换为 `[REDACTED]`，写入失败时不向 `stderr` 打印原始内容。

### 3. 归一规则与检验结果保守等价（`app/services/lab_result.py`）
- 仅将 `(+)` / `(-)` 绑定到紧邻的可识别检验名称上（如痰培养、细菌学检查），不将孤立符号或分级结果 `(++)` 误判为二元结果。
- 显式排除「未见……阳性」「待定」「不详」等模糊或否定前缀/后缀。
- 生成辅助检索键时保持原库记录不变；若原文「未做细菌学检查」与候选「痰培养阳性」互斥，则直接判定冲突并过滤。

### 4. 知识库切分与编码目标分段
- **编码库侧**：每条疾病或手术记录作为独立检索文档入库，以 `coding_type + source_version + 内容摘要` 生成稳定记录 ID，区分同名或同码的不同变体记录。
- **输入文本侧**：采用确定性规则按临床语义边界切分为独立目标，并针对限定词跨逗号分布等场景构建相邻片段组合检索窗口与 `context_queries`，保留完整原文范围用于 LLM 证据校验。

## 向量库入库逻辑

数据导入与向量入库通过后台单并发写锁保护，避免读请求看到中间状态：

1. **Excel 原子导入（`tools/import_excel.py` / `app/services/importer.py`）**：
   - 解析四张工作表，计算文件 SHA256 与行内容摘要。
   - 全表无错误时在单个 SQLite 事务中写入 `records`、`origins`（来源追溯）与 `version_maps`（跨版本转换表），随后预热对应版本的内存 BM25 索引。
   - 支持 `incremental`（按来源文件增量更新）与 `replace`（按版本全量替换）两种模式。
2. **向量索引构建（`tools/build_database.py` / `app/repositories/milvus.py`）**：
   - 支持 `local`（Milvus Lite 文件库）与 `remote`（外部 Milvus Server）双模式。
   - 疾病与手术分别建集合，采用 `COSINE` 相似度度量，按 `batch_size` 调用 Embedding 服务批量编码并执行维度、有限值及非零校验。
   - 写入 `manifests` 清单表记录向量代次、模型指纹、数据指纹与记录数，便于索引完整性校验（`tools/validate_database.py`）。

## RAG 检索与编码匹配流程

```mermaid
flowchart TD
    A[临床文本输入] --> B[文本规范化与规则分段]
    B --> C{全文唯一精确命中?}
    C -- 是 --> D[精确直通返回编码与医保映射]
    C -- 否 --> E[全文召回与逐片段混合检索]
    E --> F[RRF 多路融合与 Rerank 重排]
    F --> G[检验结果冲突过滤与相似度阈值筛选]
    G --> H[候选池配额分配与全文补选池构建]
    H --> I[LLM 批量选码]
    I --> J[跨片段原文证据连续性校验]
    J --> K[医保精确映射与人工审核规则判定]
    K --> L[按疾病记录 ID 合并去重并输出]
```

### 召回策略
- **全文 + 逐片段双粒度召回**：既保障多诊断场景下的局部精度，又通过全文补选池（上限 40 条，按疾病/手术轮询去重）找回跨片段长尾限定候选。
- **混合检索融合**：并行执行 SQLite 精确查码、中文 BM25 关键词检索与 Milvus 向量召回，通过倒数排名融合（RRF，`k=60`）合并排序，并由 Reranker 对候选重排。
- **优雅降级**：当 Embedding 或 Reranker 不可用时自动降级为 BM25 召回，在响应中返回 `status: "degraded"` 与告警详情。

### 编码映射与结果后处理
- **精确医保映射（`app/services/mapping.py`）**：严禁使用语义相似度推断医保码；按稳定记录 ID 与临床编码在 SQLite 中精确查询，输出 `mapped` / `missing` / `conflict` / `missing_clinical` / `not_selected`。
- **主码与附加码规则**：主编码存在且医保映射唯一明确时支持展示为 `clinical_code+additional_code`；若原始主码为空（仅附加码）或组合码规则未自动校验，则强制降级为 `need_review`。
- **跨片段证据核验与去重**：逐条校验 LLM 引用的 `input_text` 是否为对应原文片段的连续子串（单条失败隔离丢弃，不影响其余条目）；同一疾病记录 ID 自动合并并列展示所有关联原文片段。

## 核心模块说明

| 模块路径 | 核心职责 |
| --- | --- |
| `app/services/coding.py` | 7 阶段端到端编码编排器：分段直通、召回配额、LLM 选码、证据核验、映射审核与诊断合并 |
| `app/services/retrieval.py` | 混合检索服务：协调精确查码、BM25、Milvus 向量召回、RRF 融合与 Rerank 重排 |
| `app/services/fusion.py` | 多路召回 RRF 倒数排名融合算法（精确编码优先、稳定身份去重） |
| `app/services/mapping.py` | 临床编码到医保编码的精确映射解析与人工审核原因生成 |
| `app/services/lab_result.py` | 检验/检查结果保守等价规范化与互斥冲突校验 |
| `app/services/text.py` | 临床文本清洗、规则目标分段、相邻片段组合、数值变体与证据连续性校验 |
| `app/services/model_client.py` | 公共 HTTP 模型客户端基类（超时/指数退避重试/审计）及 `batched`、`ordered_batch_items` 工具 |
| `app/services/llm.py` | OpenAI 兼容 LLM 批量选码封装，支持结构化 JSON Schema 校验与健康探测 |
| `app/services/llm_medical_extractor.py` | 独立保留的 LLM 医疗术语抽取模块（对外接口 `POST /icdcoding/extract`），与主推荐链路解耦 |
| `app/services/tasks.py` | 单并发后台异步任务管理器（用于 Excel 导入与索引重建，支持状态持久化与异常中断恢复） |
| `app/services/importer.py` | 四工作表 Excel 编码库与跨版本映射表原子导入器 |
| `app/services/container.py` | 应用级依赖容器，统一管理读写锁、仓储、模型客户端与资源释放 |

## 快速启动

技术栈：Python 3.12、FastAPI、SQLite、Milvus Lite/Server、中文 BM25、RRF、BGE-M3、BGE Reranker、OpenAI 兼容 LLM、Gradio。模型默认通过外部 HTTP 服务调用，无需在本地下载大模型权重。

### 方式一：便携式 Docker Compose 部署（推荐）

镜像仅包含 Python 运行环境，业务代码与配置通过 `volumes` 只读挂载，数据库 `data/` 与日志 `logs/` 读写挂载。**更新数据库或业务代码无需重新构建镜像。**

```bash
# 1. 构建纯运行环境镜像（离线环境可先 docker load 基础镜像后传 BASE_IMAGE）
PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple docker compose build

# 2. 启动 API 与 Gradio 页面
docker compose up -d

# 3. 常用运维
docker compose ps
docker compose logs -f
docker compose down
```

如需迁移到新机器，可使用封装脚本：

```bash
bash docker_start.sh save   # 导出 icd-coding-system-env.tar
# 将代码目录 + docker-compose.yml + docker_start.sh + 镜像 tar 复制到新机器后：
bash docker_start.sh up
```

端口可通过 `.env` 中的 `API_PORT`（默认 `8006`）和 `UI_PORT`（默认 `17860`）覆盖。

### 方式二：Linux 虚拟环境启动

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env
cp config/config.example.yaml config/config.yaml

# 终端一：启动 API（如需局域网访问请加 API_HOST=0.0.0.0）
bash start_api.sh

# 终端二：导入编码库、构建索引并启动 Gradio 页面
set -a && source .env && set +a
.venv/bin/python -m tools.import_excel 'data/source/<编码库文件名>.xlsx' --version 湖北2.0
.venv/bin/python -m tools.build_database --version 湖北2.0
.venv/bin/python -m tools.validate_database
bash start_ui.sh
```

### 方式三：Windows 虚拟环境启动

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
Copy-Item config\config.example.yaml config\config.yaml

# 终端一：启动 API
.\start_api.ps1

# 终端二：导入编码库、构建索引并启动 Gradio 页面
$env:ADMIN_API_KEY = '与 .env 中的值一致'
.\.venv\Scripts\python.exe -m tools.import_excel 'data/source/<编码库文件名>.xlsx' --version 湖北2.0
.\.venv\Scripts\python.exe -m tools.build_database --version 湖北2.0
.\.venv\Scripts\python.exe -m tools.validate_database
.\start_ui.ps1
```

### 模型服务配置

编辑 `config/config.yaml` 填入实际模型服务地址与密钥（密钥建议通过 `${LLM_API_KEY}` 等环境变量注入，切勿提交至 Git）：

| 能力 | 地址示例 | 模型示例 |
| --- | --- | --- |
| Embedding | `http://<embedding-host>:8001/v1` | `BW-Med-bge-m3` |
| Reranker | `http://<reranker-host>:8102/v1/rerank` | `BW-Med-bge-reranker-v2-m3` |
| LLM | `https://<llm-host>/compatible-mode/v1` | `qwen3.8-27b` |

### HTTP 接口调用示例

```bash
curl -X POST 'http://127.0.0.1:8006/icdcoding/recommend' \
  -H 'Content-Type: application/json' \
  -d '{"text": "患者诊断为鼻中隔偏曲、鼻息肉"}'
```

完整接口字段说明见 [docs/Text-To-ICD.md](docs/Text-To-ICD.md)。

## 效果说明

### 精确匹配直通界面预览

输入标准诊断名 `沙门菌关节炎`，系统无需调用 LLM，直接命中临床编码 `A02.202+M01.3*` 及对应医保映射（后端耗时 `2.723 ms`）：

![精确匹配直通界面预览（沙门菌关节炎）](docs/images/exact-match-ui.png)

### 混合检索 + LLM 选码界面预览

输入口语化描述 `胃疼`，系统通过向量召回、BM25、RRF 融合与 LLM 选码推荐标准诊断 `R10.102 胃痛`（已映射），并在下方保留候选临床编码、向量相似度及 RRF 排名供人工复核：

![混合检索 + LLM 选码界面预览（胃疼）](docs/images/llm-rag-ui.png)

### 输出状态说明

- **推荐状态（`recommendation.status`）**：`recommended`（唯一确定且无降级告警）、`need_review`（需人工审核，含附加码/冲突/模型降级等场景）、`no_match`（有目标但候选不匹配）、`no_target`（无相符编码目标）。
- **医保映射状态（`insurance.mapping_status`）**：`mapped`（唯一已映射）、`missing`（未映射）、`conflict`（映射冲突）、`missing_clinical`（临床记录缺失）、`not_selected`（未选择临床编码）。
- **详细触发场景**：完整判定逻辑与 8 类待审核场景说明见 [docs/状态枚举与触发场景说明.md](docs/状态枚举与触发场景说明.md)。
- **自动化回归**：`tests/` 目录包含 208 项 `pytest` 单元测试用例，覆盖精确直通、混合召回、证据校验、映射冲突及接口契约。

## 引用与声明

- **数据来源**：湖北省卫生健康委员会公开数据 — <https://wjw.hubei.gov.cn/bmdt/ywdt/yzyg/202102/t20210220_3354180.shtml>
- **医疗免责声明**：本系统输出仅供医疗编码辅助参考与人工审核使用，不构成最终临床诊断或医保结算依据。
