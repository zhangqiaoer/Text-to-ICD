# Text-to-ICD 疾病与手术智能编码系统

基于湖北 2.0 编码库（**35,725 条疾病 + 13,664 条手术及操作，共 49,389 条**）构建的临床文本 → ICD 编码推荐与医保精确映射服务。

技术栈：Python 3.12、FastAPI、SQLite、Milvus Lite/Server、中文 BM25、RRF、BGE-M3、BGE Reranker、OpenAI 兼容 LLM、Gradio。模型默认通过外部 HTTP 服务调用，应用镜像只含运行环境，不打包业务代码与权重。

本地入口：启动服务后打开 [Gradio 页面](http://127.0.0.1:17860) · [Swagger 接口文档](http://127.0.0.1:8006/docs) · [健康检查](http://127.0.0.1:8006/api/v1/health)。

---

## 项目目录结构

```text
Text-to-ICD/
├── Dockerfile                                # 纯运行环境镜像（不打包业务代码）
├── docker-compose.yml                        # API + Gradio 双服务编排（代码/配置只读挂载，数据/日志持久化）
├── docker_start.sh                           # 便携启动/迁移脚本（build/save/load/up/restart/down/status/logs）
├── requirements.txt                          # 运行时 Python 依赖清单
├── config/
│   ├── config.example.yaml                   # 模型、检索、Milvus 与服务配置模板
│   └── config.yaml                           # 实际运行配置
├── app/
│   ├── main.py                               # FastAPI 应用工厂：中间件、异常捕获、生命周期与路由注册
│   ├── api/
│   │   ├── coding.py                         # /icdcoding/* 编码推荐、术语抽取、检索、批量与精确查码路由
│   │   ├── recommend_response.py             # 将内部编码结果投影为前端精简响应契约
│   │   ├── data.py                           # /api/v1/data/* Excel 导入、索引重建、任务与统计路由
│   │   └── health.py                         # /api/v1/health 存活检查与外部模型可用性探测
│   ├── core/
│   │   ├── config.py                         # YAML 与环境变量配置加载
│   │   ├── errors.py                         # 统一 ServiceError 业务异常
│   │   ├── locking.py                        # 写者优先读写锁（读并发、导入独占）
│   │   ├── logging.py                        # JSONL 结构化日志、request_id 与耗时统计
│   │   └── security.py                       # X-API-Key / X-Admin-Key 分级鉴权
│   ├── models/
│   │   └── schemas.py                        # 请求体、选码目标与 LLM 六字段决策 Pydantic 模型
│   ├── prompts/
│   │   └── coding_prompt.py                  # LLM 选码系统提示词
│   ├── repositories/
│   │   ├── metadata.py                       # SQLite 元数据、医保映射、版本转换与任务持久化
│   │   └── milvus.py                         # Milvus Lite/Server 向量索引管理与召回
│   └── services/
│       ├── container.py                      # 应用级依赖容器（Services）
│       ├── coding.py                         # 核心编码编排器：7 阶段端到端推荐与检索
│       ├── retrieval.py                      # 混合检索：精确查码 + BM25 + 向量 + RRF + Rerank
│       ├── fusion.py                         # 多路召回 RRF 融合算法
│       ├── mapping.py                        # 临床/医保编码映射解析与审核规则判定
│       ├── rules.py                          # 本地编码策略扩展点
│       ├── text.py                           # 文本规范化、目标分段、相邻片段组合与证据校验
│       ├── lab_result.py                     # 检验/检查结果保守等价与冲突校验
│       ├── model_client.py                   # 公共 HTTP 模型客户端基类 + batched/ordered_batch_items 工具
│       ├── embedding.py                      # 向量化服务封装（远程 HTTP / 本地 SentenceTransformer）
│       ├── reranker.py                       # 重排序服务封装（远程 HTTP / 本地 CrossEncoder）
│       ├── llm.py                            # LLM 批量结构化选码服务封装
│       ├── llm_medical_extractor.py          # 基于 LLM 的医疗术语抽取服务（独立接口保留备用）
│       ├── llm_request_log.py                # 可选 LLM 载荷审计日志（自动脱敏密钥）
│       ├── importer.py                       # Excel 编码库与跨版本映射表原子导入器
│       └── tasks.py                          # 后台单并发异步任务管理器
├── frontend/
│   ├── gradio_app.py                         # Gradio 交互测试页面
│   ├── styles.css                            # 页面样式
│   └── timings.py                            # 前端阶段耗时展示工具
├── tools/
│   ├── run_api.py                            # Uvicorn 启动入口
│   ├── import_excel.py                       # CLI 导入 Excel 编码库
│   ├── build_database.py                     # CLI 构建全量检索/向量索引
│   ├── validate_database.py                  # CLI 校验数据库与索引完整性
│   ├── acceptance.py                         # 端到端验收脚本
│   └── benchmark_timings.py                  # 接口耗时基准测试
└── docs/
    └── Text-To-ICD.md                        # 前端联调接口说明文档
```

---

## 前端展示页面（Gradio）

启动 `ui` 服务后访问 `http://<服务器IP>:17860`（Medicaltrain 映射端口为 `8103`）：

- **单框输入**：粘贴一段包含一个或多个诊断/手术的临床文本（支持疾病与手术混合描述）。
- **结果表展示**：
  - **原始文本**：同一诊断被多个片段命中时按记录 ID 自动去重，在同一行内并列展示所有关联原文片段与选码依据。
  - **类型**：`disease`（疾病） / `procedure`（手术及操作）。
  - **临床编码**：有主码且存在不同附加码时展示为 `clinical_code+additional_code`；仅有附加码时标注为附加码并进入人工审核。
  - **医保对应码与状态**：展示精确映射结果（`mapped` / `missing` / `conflict`）及可选映射项。
  - **推荐状态与理由**：`recommended`（直接推荐）、`need_review`（需人工复核）、`no_match` / `no_target`，附 LLM 选码依据及缺失信息提示。
- **调试与耗时信息**：支持查看各阶段耗时（文本处理、混合召回、重排、LLM 选码、医保映射）。

---

## 术语抽取思路（保留备用模块）

项目内保留了独立的 LLM 医疗术语抽取模块 `app/services/llm_medical_extractor.py`（对外接口 `POST /icdcoding/extract`），与当前主推荐链路的**确定性规则分段**相互解耦，可按业务需要切换或组合使用：

1. **当前主推荐链路（`POST /icdcoding/recommend`）**：
   - 使用 `text.py` 的本地确定性规则进行目标分段与相邻片段组合（零 LLM 预处理延迟）。
   - 对精确命中且无歧义的标准名称/临床编码直接直通返回，其余片段进入混合召回与 LLM 选码。
2. **LLM 术语抽取链路（`POST /icdcoding/extract`）**：
   - 直接将原始病历文本交给 LLM，抽取原文中的疾病/手术术语及其对应原文连续证据片段（`terms`）。
   - 对无法在原文中验证连续出处的输出放入 `unverified`，不做无依据猜测或改写。
   - 保留独立模块与路由，方便后续在长病历、口语化描述或自由文本场景下先抽术语再编码。
3. **检验/检查结果保守等价校验（`lab_result.py`）**：
   - 仅将 `(+)` / `(-)` 绑定到紧邻的可识别检验名称上（如痰培养、细菌学检查），防止将分级结果 `(++)` 或「未见……阳性」误判为阳性断言。
   - 原文与候选名称在相同检验项目上存在显式冲突时直接过滤（例如「未做细菌学检查」与「痰培养阳性」互斥）。

---

## 核心编码与检索流程

```mermaid
flowchart TD
    A[输入临床文本] --> B[文本规范化与规则分段]
    B --> C{全文唯一精确命中?}
    C -- 是 --> D[直通返回编码与医保映射]
    C -- 否 --> E[全文召回 + 逐片段精确/BM25/向量检索]
    E --> F[RRF 融合 + Rerank 重排 + 检验结果冲突过滤]
    F --> G[片段轮询配额 + 全文补选池构建上限 40 条]
    G --> H[LLM 批量选码与短 ID 映射]
    H --> I[跨片段连续原文证据校验 / 单条失败隔离]
    I --> J[医保精确映射与审核规则判定]
    J --> K[同一疾病按记录 ID 合并去重并返回]
```

---

## 核心接口概览

| 接口 | 方法 | 说明 |
| --- | --- | --- |
| `/icdcoding/recommend` | `POST` | 主推荐接口（精简响应契约），返回临床编码、医保映射、原文依据与审核状态 |
| `/icdcoding/extract` | `POST` | 医疗术语抽取接口（保留备用），提取术语与原文证据 |
| `/icdcoding/search` | `POST` | 纯候选检索接口，不调用 LLM 选码 |
| `/icdcoding/batch` | `POST` | 批量编码接口，单条失败隔离 |
| `/icdcoding/{kind}/{code}` | `GET` | 精确查码与医保映射查询 |
| `/api/v1/health` | `GET` | 服务存活检查（仅检查 SQLite） |
| `/api/v1/models/status` | `GET` | 逐项探测 Embedding / Reranker / LLM 可用性 |
| `/api/v1/data/*` | `POST`/`GET` | 管理接口：Excel 导入、索引重建、任务查询与统计 |

调用示例：

```bash
curl -X POST 'http://127.0.0.1:8006/icdcoding/recommend' \
  -H 'Content-Type: application/json' \
  -d '{"text": "患者诊断为鼻中隔偏曲、鼻息肉"}'
```

更多字段说明见 [docs/Text-To-ICD.md](docs/Text-To-ICD.md)。

---

## 快速启动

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

如需迁移到新机器，可使用封装脚本导出/导入镜像：

```bash
bash docker_start.sh save   # 导出 icd-coding-system-env.tar
# 将代码目录 + docker-compose.yml + docker_start.sh + 镜像 tar 复制到新机器后：
bash docker_start.sh up
```

端口可通过 `.env` 中的 `API_PORT`（默认 `8006`）和 `UI_PORT`（默认 `17860`）覆盖。

### 方式二：本地虚拟环境启动（Linux）

```bash
cd /home/zhangyuan/mywork/Text-to-ICD/icd10-icd9cm3-rag
set -a; [ -f .env ] && source .env; set +a

# 启动 API（开放内网访问）
API_HOST=0.0.0.0 nohup .venv-linux/bin/python -m tools.run_api > logs/api.log 2>&1 &

# 启动 Gradio 页面（开放内网访问）
GRADIO_SERVER_NAME=0.0.0.0 nohup .venv-linux/bin/python -m frontend.gradio_app > logs/ui.log 2>&1 &
```

### 模型服务配置

在 `config/config.yaml` 中配置三类外部模型服务：

| 能力 | 默认地址 | 默认模型 |
| --- | --- | --- |
| Embedding | `http://172.16.40.32:8001/v1` | `BW-Med-bge-m3` |
| Reranker | `http://172.16.40.32:8102/v1/rerank` | `BW-Med-bge-reranker-v2-m3` |
| LLM | `https://llm-jg8oag6vupspbc89.cn-beijing.maas.aliyuncs.com/compatible-mode/v1` | `qwen3.8-27b` |

当 Embedding 或 Reranker 暂不可用时，系统会自动降级使用 BM25 召回并在响应中返回 `status: "degraded"` 与对应 `warnings`。
