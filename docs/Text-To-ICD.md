
**接口** `POST /icdcoding/recommend`  
**请求格式** `Content-Type: application/json`  
**服务地址**   
```
http://172.16.40.32:8006/icdcoding/recommend
```
### 请求参数

| 字段                  | 类型      | 必填  | 默认值     | 说明                              |
| ------------------- | ------- | --- | ------- | ------------------------------- |
| `text`              | string  | 是   | —       | 原始临床文本，1–20,000 字符。一次可传多个诊断或手术。 |
| `return_candidates` | boolean | 否   | `false` | `true` 返回其他候选码，`false` 省略候选列表。  |
| `top_k`             | integer | 否   | `5`     | 未精确命中时的，编码候选截取上限，范围 1–30        |

**请求示例**

```
{
  "text": "鼻中隔偏曲；鼻子长了息肉",
  "return_candidates": true,
  "top_k": 5
}
```


### 响应结果

| 内容        | 字段                                                                                           | 含义                                                                                                         |
| --------- | -------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| 请求编号      | `request_id`                                                                                 | 请求id。                                                                                                      |
| 请求状态      | `status`                                                                                     | `success` 正常完成，`degraded` 有告警且可能仍有可用结果。                                                                    |
| 编码库版本     | `data_version`                                                                               | 本次使用的编码库版本，例如 `湖北2.0`。                                                                                     |
| 处理耗时      | `processing_time_ms`                                                                         | 服务端处理耗时，单位毫秒。                                                                                              |
| 请求告警      | `warnings[]`                                                                                 | 请求级告警。每条通常包含 `code` 和 `message`，无告警时为空数组。                                                                  |
| 页签数量      | `counts.disease`、`counts.procedure`                                                          | 已选出临床编码的疾病和手术及操作结果数。                                                                                       |
| 编码结果      | `results[]`                                                                                  | 返回的结果数组，可包含推荐、待审核、无匹配和无编码目标的条目。                                                                            |
| 结果 ID     | `r.candidate_id`                                                                             | 所选记录的稳定 ID，未选码时为 `null`。                                                                                   |
| 原始文本      | `r.source_texts[]`                                                                           | 必返回的原文数组。多段原文可在同一结果卡内逐行显示。                                                                                 |
| 类型        | `r.coding_type`                                                                              | `disease` 疾病诊断，`procedure` 手术及操作。                                                                          |
| 临床编码、临床名称 | `r.clinical.code`、`r.clinical.name`                                                          | 未选码时 `r.clinical` 为 `null`，这两项留空。                                                                          |
| 编码来源      | `r.clinical.code_field`                                                                      | `clinical_code` 取自临床主码，`additional_code` 取自附加码。                                                            |
| 附加码       | `r.clinical.additional_code`                                                                 | 当前记录的附加码，无值时未留空。                                                                                           |
| 医保编码、医保名称 | `r.insurance.code`、`r.insurance.name`                                                        | 单条医保对应关系，字段可能为 `null`。                                                                                     |
| 医保映射列表    | `r.insurance.options[]`                                                                      | 当前已选临床编码的医保对应关系列表，每项包含医保 `code` 和 `name`                                                                   |
| 映射状态      | `r.insurance.mapping_status`                                                                 | `mapped` 已映射，`not_selected` 未选择临床编码，`missing` 未映射，`conflict` 映射冲突，`missing_clinical` 临床记录缺失。               |
| 推荐状态      | `r.recommendation.status`                                                                    | `recommended` 推荐，`need_review` 待审核，`no_match` 无匹配，`no_target` 无编码目标。                                       |
| 理由        | `r.recommendation.reason`                                                                    | 展示选码理由或审核说明。                                                                                               |
| 依据        | `r.recommendation.evidence[]`                                                                | 选码所引用的连续原文片段。                                                                                              |
| 待补充信息     | `r.recommendation.missing_information[]`                                                     | 模型输出的需要补充或核对的信息，一般为空                                                                                       |
| 关联表现      | `r.related_manifestations[]`                                                                 | 按附加码查库每项包含 `clinical_code`、`clinical_name` 和 `insurance_options[]`。关联名称可能为 `null`，医保选项每项有 `code` 和 `name`。 |
| 其他候选码     | `r.candidates[]`                                                                             | `return_candidates: true` 时返回，已排除当前选中的记录。展示数量取数组长度。                                                        |
| 候选明细      | r.candidates[].candidate_id、.clinical_code、.clinical_name、.code_field、.final_rank、.insurance | 包含候选 ID、临床编码和名称、编码来源、原始排名及医保映射。`final_rank` 可能缺省，医保字段和映射状态沿用上表定义。                                          |
| 单条结果告警    | `r.warnings[]`                                                                               | 当前结果的告警，无告警时为空数组。                                                                                          |
|           |                                                                                              |                                                                                                            |


示例

```
curl -X POST 'http://172.16.40.32:8006/icdcoding/recommend'   
-H 'Content-Type: application/json'   
-d '{"text":"鼻中隔偏曲；胃疼；胆囊切除术","return_candidates":true}'

```


```
request_id: d04e1216-0825-48dd-8bf3-ef3be36caefa
status: success
data_version: 湖北2.0
processing_time_ms: 9193.528
warnings: []
counts.disease: 2
counts.procedure: 1

results[0].candidate_id: 3e7e6da73164bfbe9393694b2d21c305d49959e3381e30178d0b02b805d44250
results[0].coding_type: disease
results[0].source_texts: ["鼻中隔偏曲"]
results[0].clinical.code: J34.200
results[0].clinical.name: 鼻中隔偏曲
results[0].clinical.code_field: clinical_code
results[0].clinical.additional_code: 
results[0].insurance.code: J34.200
results[0].insurance.name: 鼻中隔偏曲
results[0].insurance.mapping_status: mapped
results[0].insurance.options[0].code: J34.200
results[0].insurance.options[0].name: 鼻中隔偏曲
results[0].recommendation.status: recommended
results[0].recommendation.reason: 唯一标准名称或临床编码精确命中
results[0].recommendation.evidence: ["鼻中隔偏曲"]
results[0].recommendation.missing_information: []
results[0].related_manifestations: []
results[0].warnings: []
results[0].candidates: []

results[1].candidate_id: 8e28b60cf740cd64a8bc3e8a6406d783ebd2ed91b759bbda2835c4bcefb1265c
results[1].coding_type: disease
results[1].source_texts: ["胃疼"]
results[1].clinical.code: R10.102
results[1].clinical.name: 胃痛
results[1].clinical.code_field: clinical_code
results[1].clinical.additional_code: 
results[1].insurance.code: R10.102
results[1].insurance.name: 胃痛
results[1].insurance.mapping_status: mapped
results[1].insurance.options[0].code: R10.102
results[1].insurance.options[0].name: 胃痛
results[1].recommendation.status: recommended
results[1].recommendation.reason: “胃疼”与候选名称“胃痛”语义一致，为最匹配项。
results[1].recommendation.evidence: ["胃疼"]
results[1].recommendation.missing_information: []
results[1].related_manifestations: []
results[1].warnings: []
results[1].candidates[0].candidate_id: d29f76a2a49fb07d95cdecfdd592cd239227aaa4ec4ab5529e019313d4b8dcca
results[1].candidates[0].clinical_code: R10.402
results[1].candidates[0].clinical_name: 腹痛
results[1].candidates[0].code_field: clinical_code
results[1].candidates[0].final_rank: 2
results[1].candidates[0].insurance.code: R10.402
results[1].candidates[0].insurance.name: 腹痛
results[1].candidates[0].insurance.mapping_status: mapped
results[1].candidates[1].candidate_id: 42d4ea5e15784a5334a3bfd6126052648741113993002e7aff44b48fa00abfef
results[1].candidates[1].clinical_code: S36.300
results[1].candidates[1].clinical_name: 胃损伤
results[1].candidates[1].code_field: clinical_code
results[1].candidates[1].final_rank: 3
results[1].candidates[1].insurance.code: S36.300
results[1].candidates[1].insurance.name: 胃损伤
results[1].candidates[1].insurance.mapping_status: mapped
results[1].candidates[2].candidate_id: d6116506cf785278baf6d353db9b1447bf100021607170e1398c69e4705a4685
results[1].candidates[2].clinical_code: R52.900
results[1].candidates[2].clinical_name: 疼痛
results[1].candidates[2].code_field: clinical_code
results[1].candidates[2].final_rank: 4
results[1].candidates[2].insurance.code: R52.900
results[1].candidates[2].insurance.name: 疼痛
results[1].candidates[2].insurance.mapping_status: mapped
results[1].candidates[3].candidate_id: 347510942bf4619d20ac8ecf9ddb90c2cebbef600316008a5ed3d34195781e02
results[1].candidates[3].clinical_code: S39.907
results[1].candidates[3].clinical_name: 腹部损伤
results[1].candidates[3].code_field: clinical_code
results[1].candidates[3].final_rank: 5
results[1].candidates[3].insurance.code: S39.907
results[1].candidates[3].insurance.name: 腹部损伤
results[1].candidates[3].insurance.mapping_status: mapped

results[2].candidate_id: 72576bbd4fb903274adc225be4e126805f8f84c43d1052d3522c17b8c4cf2d51
results[2].coding_type: procedure
results[2].source_texts: ["胆囊切除术"]
results[2].clinical.code: 51.2200
results[2].clinical.name: 胆囊切除术
results[2].clinical.code_field: clinical_code
results[2].clinical.additional_code: 
results[2].insurance.code: 51.2200
results[2].insurance.name: 胆囊切除术
results[2].insurance.mapping_status: mapped
results[2].insurance.options[0].code: 51.2200
results[2].insurance.options[0].name: 胆囊切除术
results[2].recommendation.status: recommended
results[2].recommendation.reason: 唯一标准名称或临床编码精确命中
results[2].recommendation.evidence: ["胆囊切除术"]
results[2].recommendation.missing_information: []
results[2].related_manifestations: []
results[2].warnings: []
results[2].candidates: []
```