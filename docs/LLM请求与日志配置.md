# OpenAI 兼容 LLM 配置

编辑 `config/config.yaml` 的 llm 节，重启 API 生效。下列地址、模型、密钥仅为占位示例，保留你的实际配置即可：

```yaml
llm:
  provider: openai_compatible
  base_url: https://your-model-service/compatible-mode/v1
  api_key: "填写实际密钥"
  model: your-model-name
  temperature: 0.0
  max_tokens: 2048
  timeout: 120

  response_format:
    type: json_object

  extra_body:
    enable_thinking: false

  # 以下是本工程日志配置，不会发送给模型服务。
  request_logging:
    enabled: true
    save_input: true
    save_output: true
    path: logs/llm_io.jsonl
    retention_days: 14
```

## 布尔开关和启动检查

布尔值填写 `true` 或 `false`，例如 `enabled: true`。`ture` 是拼写错误，不能解释为布尔值。程序不会静默把未知字符串当作 true，以免意外开启正文日志。

```powershell
.\.venv\Scripts\python.exe -m tools.run_api --check-config
```

校验成功显示 `Configuration OK`，不会启动服务。错误会指出配置字段，例如：

```text
配置校验失败：
llm.request_logging.enabled: 必须填写 true 或 false，注意拼写，不要加引号
```

YAML 语法错误会提示行列号，不回显包含密钥的源代码。确认配置正确后执行 `start_api.ps1`。

## 回复格式

response_format 使用 OpenAI 兼容对象结构：

```yaml
response_format:
  type: json_object
```

其他写法：

- `type: json_schema`：未提供 json_schema 时，程序自动填写当前批量编码输出 Schema；也可提供完整自定义 json_schema 对象。
- `type: text`：服务端按文本模式返回。
- `response_format: null`：新配置中不发送格式约束。

医学编码业务仍要求可校验的 JSON。text/null 不会取消原文证据、临床候选和映射校验；自由文本或非法 JSON 返回待审核候选，不直接当作最终编码。

## 思考与厂商扩展参数

统一使用 extra_body：

```yaml
extra_body:
  enable_thinking: false
```

false 关闭、true 开启。不填写该键则沿用服务默认行为；不要将 null 当成 false。

extra_body 对应 OpenAI SDK 的扩展参数概念，但本工程用 HTTP 直接调用，因此发送时将其中的参数展开到请求体，实际发送的是 `enable_thinking: false`，不是 `extra_body: {enable_thinking: false}`。

需要嵌套参数的服务可直接写：

```yaml
extra_body:
  chat_template_kwargs:
    enable_thinking: false
  other_vendor_option: 1
```

允许任意嵌套厂商参数，不维护固定厂商白名单。标准 model、messages、temperature、max_tokens 和 response_format 仍由顶层配置及程序设置，不能通过 extra_body 覆盖。该对象会深拷贝，不修改配置原值。

思考模式、非流式、JSON 格式的组合支持取决于模型服务。本工程当前非流式；不支持的组合会报告模型错误，不自动改参数或追加请求。

旧 structured_output、enable_thinking、thinking_parameter、model_params 仍兼容读取，但主配置已移除这些重复项。新配置以本页对象写法为准；extra_body 覆盖旧 model_params 中同名厂商参数。旧配置同时显式使用 structured_output 和 response_format:null 时仍保留原先的格式回退语义。

参考：[千问思考模式](https://platform.qianwenai.com/docs/developer-guides/text-generation/thinking)、[千问结构化输出](https://help.aliyun.com/zh/model-studio/qwen-structured-output)。

## 输入与原始输出日志

- request_logging.enabled 是总开关；默认值为 false。当前工程配置已按用户选择修正为 true。
- save_input 保存实际发送的最终请求体，包括系统提示词、原文、临床参考、格式及思考参数。
- save_output 保存完整 HTTP 原始响应文本，在状态检查、JSON 解析和业务校验之前发生。模型实际返回的 content、reasoning_content、usage 等均保留，HTTP 错误或非法 JSON 也可查看。
- 输入输出可分别关闭；两者都 false 时不创建日志文件。超时没有响应时只记录错误码，不填写虚构原始响应。

日志以 request_id、call_id 关联，原始医学文本不会自动脱敏；HTTP 认证头不写入，已知 API Key、凭据字段和 Bearer 内容会遮盖。因此日志不是字节级完全不变的副本。普通 app.jsonl 仍只记状态、ID、阶段和计时。

path 相对于项目根目录，按日轮转，retention_days 控制保留份数。logs 已由 Git 忽略。关闭开关不会删除历史记录。写日志失败只记录 llm_io_log_failed 元数据，不把正文输出到 stderr，也不影响业务或增加模型调用。

## 代码位置

- app/services/llm.py：标准字段、extra_body 与回复格式合成；单次结构化选码。
- app/services/model_client.py：发送前及原始响应接收后的日志钩子。
- app/services/llm_request_log.py：日志开关、轮转、凭据遮盖及写入失败处理。
- app/core/config.py：配置结构和错误提示。
- tools/run_api.py：启动校验与 --check-config 命令。
