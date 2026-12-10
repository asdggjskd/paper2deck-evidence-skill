# 好任务

论文与学术演示之间存在结构性差异：论文允许连续论证与回读，演示则要求每页形成可讲解、可核验且受版式约束的主张。通用生成流程容易丢失贡献主线，错配图号与正文引用，或将长段落压入模板后无法阅读。本作品处理的是“将真实论文转换为证据可追溯、可编辑、可渲染检查的学术 PPT”，不生成论文结论，不把合成图冒充科研数据，也不替代科研绘图。

# 好作品

## 调用与输入

在评测或本地 Skill 目录中执行两阶段流程：

```sh
python3 run.py --case /input/case.json --out /app/output --work /app/work --prepare-only
# Agent 阅读真实论文、source_index.json 和 layout_map.json，按 schema 重写 work/outline.json
python3 run.py --case /input/case.json --out /app/output --work /app/work --outline /app/work/outline.json
```

输入为单个 `case.json`、原始 `task.md`、论文 PDF/研究材料以及真实 PPTX/PPTM 模板。页数、听众、语言、时长与起始演示文稿要求从案例和任务说明读取，不能由包内预设覆盖。`schema/` 给出案例、页级大纲和结果字段；`examples/` 仅含标注为示例的合成接口，不是正式案例答案。

## 方法与输出

- `source_index.json` 保存逐页文本、章节、图表标题与 PDF 坐标；每条证据包含页码、图/表/章节定位和逐字引用。
- 页面按问题、方法、关键结果、结论和有来源的局限组织。程序回查同一页的引用，并核对有符号小数、科学计数法和单位；数字无出处或单位冲突的页面不进入演示文稿，超过四条要点时保留前四条并记录删改。
- 引文存在少量转写差异时，仅在原声明页内采用唯一高相似度真实原句，并保留原引文、替换文本与相似度；无匹配或候选歧义时仍拒绝该页。
- 图表仅从原 PDF 页按坐标裁剪，保留来源图号与页码；自动定位先匹配完整图注文本块，位置不唯一时要求显式坐标。无法确定边界时记录限制，不生成替代数据图。
- PPTX 直接打开给定模板，按 layout 名称或索引使用占位符，保留母版、版式和主题。保留起始页时，原有页计入总页数约束，准备阶段给出可新增页预算。图片等比缩放，文本不使用自动压缩；最多降低 4 pt，仍溢出则验收失败。
- 备注分别描述过渡、强调点和问答备用证据，不与页面文本复制拼接。
- 优先使用 LibreOffice 将实际 PPTX 导出为 PDF，再生成逐页 PNG 并检查页数和非空预览。缺少渲染器时只交明确标记的 `outline-preview.pdf`，案例保持未完成。

正常运行输出 `deck.pptx`、`deck.pdf`、`page-01.png` 等预览、`outline.json`、`pages.json`、`layout_map.json`、`evidence_report.json`、`render_report.json`、`probe.json`、`verification.json` 和 `result.json`。`result.json` 根部镜像所有 `output_contract` 字段，分离 `parse.status` 与 `case_status`，并保留来源、异常、不确定性和修改记录。

依赖见 `requirements.txt`；另外需要 LibreOffice/soffice 才能声称实际 PPTX 渲染通过，`pdftotext`/`pdftoppm` 可作为部分步骤的降级工具。无需外部 API、向量数据库或运行时生成模型。适用边界为具有可提取文本层的论文或材料；扫描件需先 OCR，加密 PDF、错误图号、缺失模板与不确定公式均须显式报告。

# 好效果

质量增益的机制不是增加页面或改变配色，而是将科学判断与确定性验证连接起来：Agent 负责贡献主线、页级主张和备注，程序负责逐字证据回查、数字核对、原页裁剪、模板继承、可编辑性回读与真实渲染检查。同一输入可复用同一中间大纲和版式映射重复构建，减少逐页人工查找来源和修复导出的工作。

平台负责三个固定案例及基础 Agent/Skill Agent 的同输入重复对照，本提交不预写隐藏案例、白板、分数或未执行的对比结论。包内 `SUBMISSION.md` 的效果说明以可复核机制为限；本地合成测试只验证接口和故障处置，不能替代真实论文的科研质量评价。

维护时应保持 `SKILL.md` 与 `schema/outline.schema.json` 同步。准备阶段只完成索引和草稿，状态为 `incomplete`，必须继续编译；程序异常则为 `failed`，不得误写为输入阻塞。修改后应复测正常合成案例、双栏与断词引文、负数与单位、错误引用、缺失或损坏来源、保留起始页后的超页数、图号多命中和无渲染器情形，并运行 `python3 check_pack.py <skill目录>` 检查文本包约束。
