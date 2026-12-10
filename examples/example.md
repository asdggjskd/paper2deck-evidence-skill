# 最小调用示例（合成接口，不是正式案例结果）

1. 将 `minimal_case.json` 中两个路径替换为本地真实论文 PDF 和模板 PPTX；示例 JSON 本身不包含二进制文件。
2. 执行准备命令：

```sh
python3 run.py --case examples/minimal_case.json --out ./example-output --work ./example-work --prepare-only
```

3. 准备阶段不生成 PPT，`result.json` 中 `case_status=incomplete` 属于正常中间状态，应继续后续步骤。参考 `outline.example.json` 和 `schema/outline.schema.json`，根据实际论文逐页改写 `./example-work/outline.draft.json`，保存为 `./example-work/outline.json`。示例中的合成引文不能用于真实论文。
4. 编译并检查：

```sh
python3 run.py --case examples/minimal_case.json --out ./example-output --work ./example-work --outline ./example-work/outline.json
python3 check_pack.py .
```

示意结果结构如下；它不是一次已执行的正式案例，也不表示评分：

```json
{
  "case_id": "synthetic-interface-example",
  "parse": {"status": "ok", "notes": []},
  "case_status": "incomplete",
  "artifact": {"editable_source": "deck.pptx", "exports": ["outline-preview.pdf"], "preview": "page-01.png"},
  "missing_information": [{"field": "rendered_pdf", "reason": "示例：未提供实际 Office 渲染器"}]
}
```

附近非触发任务：无论文来源的普通宣传 PPT、要求生成科研数据图、要求润色论文正文。这些任务不属于本 Skill 的证据化论文转演示范围。
