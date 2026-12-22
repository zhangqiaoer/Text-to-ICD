# Text-to-ICD 疾病与手术智能编码系统

这是一个面向临床文本的疾病与手术智能编码及医保精确映射系统，基于湖北 2.0 编码库（**35,725 条疾病 + 13,664 条手术及操作，共 49,389 条**），集成**规则精确直通**、**BM25 + Milvus 向量混合检索 + RRF 融合 + Rerank 重排**以及**OpenAI 兼容 LLM 批量选码**。

技术栈：Python 3.12、FastAPI、SQLite、Milvus Lite/Server、中文 BM25、RRF、BGE-M3、BGE Reranker、OpenAI 兼容 LLM、Gradio。模型默认通过外部 HTTP 服务调用，Docker 镜像只包含运行环境，不打包业务代码与权重。

本地入口：启动服务后打开 [Gradio 页面](http://127.0.0.1:17860/) · [Swagger 接口文档](http://127.0.0.1:8006/docs) · [健康检查](http://127.0.0.1:8006/api/v1/health)。

## 项目目录结构

```text
Text-to-ICD/
├── .gitignore                                # 忽略缓存、本地虚拟环境、数据库与日志
├── README.md                                 # 项目说明、界面预览、术语抽取思路、流程与启动方式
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
    ├── Text-To-ICD.md                        # 前端联调接口说明文档
    └── images/
        ├── exact-match-ui.png                # 精确匹配直通结果界面预览（沙门菌关节炎）
        └── llm-rag-ui.png                    # 混合检索 + LLM 选码与候选明细界面预览（胃疼）
```

## 界面预览

### 精确匹配直通（标准名称 / 临床编码唯一命中）

输入标准诊断名 `沙门菌关节炎`，系统无需调用 LLM，直接命中临床编码 `A02.202+M01.3*` 及对应医保映射（后端耗时 `2.723 ms`）：

![精确匹配直通界面预览（沙门菌关节炎）](docs/images/exact-match-ui.png)

### 混合检索 + LLM 选码与候选编码明细

输入口语化描述 `胃疼`，系统通过向量召回、BM25、RRF 融合与 LLM 选码推荐标准诊断 `R10.102 胃痛`（已映射），并在下方保留候选临床编码、向量相似度及 RRF 排名供人工复核：

![混合检索 + LLM 选码界面预览（胃疼）](docs/images/llm-rag-ui.png)

## 功能概览

| 功能模块 | 接口路径 | 规则 / 模型依据 | 页面 / 响应输出 |
| --- | --- | --- | --- |
| 智能编码推荐（精简契约） | `POST /icdcoding/recommend` | 精确直通 + 混合召回 + LLM 批量选码 + 医保映射 | 临床编码（支持 `clinical_code+additional_code`）、医保码与映射状态、选码理由与原文依据 |
| 医疗术语抽取（保留备用） | `POST /icdcoding/extract` | `llm_medical_extractor.py` + 原文连续性校验 | 结构化术语列表 `terms` 及未验证输出 `unverified` |
| 纯候选检索 | `POST /icdcoding/search` | SQLite 精确 + BM25 + Milvus 向量 + RRF + Rerank | 候选记录、相似度分数与 RRF 排名（不调用 LLM） |
| 批量编码 | `POST /icdcoding/batch` | 逐条隔离执行，单条失败不影响整批 | 每条对应的推荐/检索结果或错误对象 |
| 精确查码 | `GET /icdcoding/{kind}/{code}` | SQLite 精确匹配（`disease` / `procedure`） | 原始编码记录及医保映射状态（`mapped` / `missing` / `conflict`） |

- 前端支持单框输入一个或多个疾病/手术描述（自动识别混合类型），同一诊断被多个片段命中时按记录 ID 去重并在同一格并列展示所有关联原文。
- 当仅存在附加码（主编码为空）或医保映射存在冲突/缺失时，结果自动降级为 `need_review` 交由人工审核。
- 「检索设置」中可按需开关 **启用 Reranker**、**启用 LLM** 及 **显示阶段耗时**。

## 术语抽取思路

项目保留了独立的 LLM 医疗术语抽取模块 `app/services/llm_medical_extractor.py`（对外接口 `POST /icdcoding/extract`），与当前主推荐链路的**确定性规则分段**相互解耦，可按业务需要切换或组合使用：

1. **当前主推荐链路（`POST /icdcoding/recommend`）**：
   - 使用 `app/services/text.py` 的本地确定性规则进行目标分段与相邻片段组合（零 LLM 预处理延迟）。
   - 对精确命中且无歧义的标准名称/临床编码直接直通返回（如上图「沙门菌关节炎」`2.723 ms` 返回），其余片段进入混合召回与 LLM 选码。
2. **LLM 术语抽取链路（`POST /icdcoding/extract`，保留备用）**：
   - 直接将原始病历文本交给 LLM，抽取原文中的疾病/手术术语及其对应原文连续证据片段（`terms`）。
   - 对无法在原文中验证连续出处的输出放入 `unverified`，不做无依据猜测或改写，便于在长病历或自由口语场景下先抽术语再编码。
3. **检验/检查结果保守等价校验（`app/services/lab_result.py`）**：
   - 仅将 `(+)` / `(-)` 绑定到紧邻的可识别检验名称上（如痰培养、细菌学检查），避免将分级结果 `(++)` 或「未见……阳性」误判为阳性断言。
   - 原文与候选名称在相同检验项目上存在显式冲突时直接过滤（例如「未做细菌学检查」与「痰培养阳性」互斥）。

## 核心编码与检索流程

```mermaid
flowchart TD
    A[输入临床文本] --> B[文本规范化与规则分段]
    B --> C{全文唯一精确命中?}
    C -- 是 --> D[直通返回编码与医保映射]
    C -- 否 --> E[全文召回 + 逐片段精确/BM25/向量检索]
    E --> F[RRF 融合 + Rerank 重排 + 检验结果冲突过滤]
    F --> G[片段轮询配额 + 全文补选池构建（上限 40 条）]
    G --> H[LLM 批量选码与短 ID 映射]
    H --> I[跨片段连续原文证据校验 / 单条失败隔离]
    I --> J[医保精确映射与审核规则判定]
    J --> K[同一疾病按记录 ID 合并去重并返回]
```

## 本地启动与接口概览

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

### HTTP 接口调用示例

```bash
curl -X POST 'http://127.0.0.1:8006/icdcoding/recommend' \
  -H 'Content-Type: application/json' \
  -d '{"text": "患者诊断为鼻中隔偏曲、鼻息肉"}'
```

完整请求/响应字段说明见 [docs/Text-To-ICD.md](docs/Text-To-ICD.md)。
