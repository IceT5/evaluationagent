# Review: 
- verdict: issues
- blockers: ["🟡[重要] _run_both_compare 双重 save_comparison 导致数据孤儿：_run_cicd_compare(compare_agent.py:268) 和 _run_ai_compare(compare_agent.py:406) 各自调用 storage.save_comparison(...)，各自生成独立 comparison_id 与独立 comparisons/<id>/ 目录。both 模式下 _run_both_compare(439/446) 先后调用两者，于是磁盘写入两份对比。返回的 comparison_dir 继承自 cicd_result(:466 **cicd_result)，即 CICD 的目录；AI 的 compare.html/compare.md 落在另一个 comparison_id 下，永不展示、不链接、用户不可达。这违反 CLAUDE.md 的 *_assembled_data/report_artifacts 单一真相源精神（同一逻辑对比产生两份孤儿报告），且 compare_projects() 返回的 ComparisonResult 只承载 CICD 的 comparison_id，AI 报告事实上丢失。修复建议：both 模式只存一次——把 cicd+ai 合并进一个 comparison_result 后只调一次 save_comparison，或在 _run_ai_compare 提取 save 逻辑成内部方法、由 _run_both_compare 复用单一 id。"]
- summary: 独立 review 完成。逐条对照 CLAUDE.md 禁止事项速查表 + safe_run grep + 代码复用检查，22 个新单测全绿，无阻塞红线。verdict=issues（1 项重要 + 2 项建议）。

【禁止事项逐条对照】
- 裸 .run(：仅 base_agent.py:272 的 self.run(state)（safe_run 内部合法）+ 2 处 docstring 文本，无违规。
- ThreadPoolExecutor/裸 RunnableParallel：compare_agent 无命中。
- 绕过 LangGraph 调 Agent：无；CompareAgent 经 safe_run（测试调用 agent.safe_run(state) 验证）。
- 从 merged_response 反向提取：无；AI 链路消费 ai_data.json / analysis_summary.json / domain_mapping.json，符合 *_assembled_data 单一真相源。
- 并行节点展开 **state：CompareAgent 非并行节点，return {**state, ...} 合法。
- report_contract 未冻结改章节：本次是 compare 报告生成（report_artifacts 一侧），未触碰主链路 report_contract。
- 新增 Agent 三连：本次未新增 Agent，CompareAgent 早已接入 main_graph，无需补登记。

【safe_run grep】✅ 全部合规（见上）。

【代码复用检查】
- 🟢[建议] compare_agent.py 内 _markdown_to_html(:1287) 与 evaluator/utils/prompt_utils.py:116 markdown_to_html 功能重复；本次 diff 已把 import 改成本地方法，prompt_utils 版本不再被任何 src 引用（grep 确认）——可考虑后续统一到一处，避免双份维护。
- 🟢[建议] _generate_ai_compare_html(:1322) 与 _generate_compare_html(:1605) 的 CSS+卡片骨架重复约 200 行（注释里也写了"复用 CICD 的 CSS"）。属 CLAUDE.md 提及的 reviewer-reporter 重构技术债范围，当前未阻塞，建议后续抽公共 HTML 渲染基座。

【其他验证】
- bug#1 NameError 修复（:144 补取 version_a/version_b）+ 回归单测 TestCicdCompareLlmPathNameError 通过；bug#2 winner tie/N/A（DimensionResult.winner）+ HTML/终端渲染 None 防护到位；bug#3 domains 改读 domain_mapping.json（_domain_names 兼容 list[str]/list[dict]/dict）。
- storage _get_version_dir 前缀匹配（v1 → v1_<ts>，不误撞 v10_）+ Ambiguous/No-match ValueError 分支正确，wrapper get_version_dir catch 为 None；6 单测全过。
- cli _handle_compare 分支渲染（cicd/ai/both）+ ai_diff 键名归一化（normalized）逻辑正确，4 单测全过；CICD 路径 :.0f 安全（score 经 LLM fallback 恒为 0-100 float，AI 路径全 None 防护）。
- ruff：本次未引入新错误（compare_agent F541 为既有，行号 1502→1585 纯增量位移；其余 F841/F401 均为预存）。
- 22 单测全绿（pytest 1.95s）。

【唯一需修】both 模式双重 save_comparison → AI 报告孤儿（见 blockers）。建议合并为单次落盘后再交付。

---

【主 agent 收尾：blocker 已采纳修复并验证（本次交付内闭环）】
- 🟡blocker 已修：_run_both_compare 重构为单次 save。
  - _run_cicd_compare / _run_ai_compare 新增内部 `_persist: bool = True` 关键字参数（False 时只生成 md/html 不落盘，随 comparison_result 带出）。
  - _run_both_compare 两次 `_persist=False` → 合并 md（CICD + "\n\n---\n\n" + AI）+ html（新增 `_merge_html` 提取 secondary body 追加到 primary，避免双 doctype）→ 单次 save_comparison 落盘，comparison_dir 唯一。
  - 新增回归单测 TestBothCompareSingleSave::test_both_compare_single_save：断言 save 仅 1 次 + 合并 md 含「CI/CD 架构对比报告」与「AI 工程化对比报告」两段 + ai_diff 仍透传（不回归阻塞#1）。
- 验证：ruff format --check ✓；ruff check 零新增（F541 :1659 为既有 _generate_compare_markdown）；pytest compare+storage+cli 23 passed（含新回归 + test_run_both_compare_passthrough + bug#1 NameError 回归）。
- 🟢建议未处理（_markdown_to_html 与 prompt_utils 重复、AI/CICD HTML CSS 约 200 行重复）→ 记为后续技术债（reviewer-reporter 重构范围），不阻塞本次。
- verdict 状态：issues 中唯一 🟡blocker 已闭环；2 项 🟢建议留存后续。

【补充修复（交付后实测）：参数顺序无关解析】
- 用户实测 `/compare pytorch TensorRT-LLM --type ai --version-a v49_.. --version-b v104_..` 解析失败、回退帮助。
- 根因：`CommandParser` compare 正则把可选参数顺序写死（--version-a/--version-b/--type/--dim），本次帮助示例改为 --type 在前与之矛盾，整条正则失配。
- 修复（cli/app.py）：正则放宽为捕获 `options` 残串 + 新增 `_parse_compare_options` token 解析（顺序无关，向后兼容）；帮助文案标注顺序任意。
- 测试：tests/cli/test_command_parser.py 7 用例全过（含用户报错顺序）。本次交付遗漏，归因于首次修复未覆盖"正则顺序固定"这一既有约束。

【补充修复 2（实测）：latest 解析 + 版本字典序】
- 用户 `/compare A B --type ai --version-a <v>`（未指定 B 版本）报"B 的 AI 数据不存在"，实际数据存在。
- 根因（storage/manager.py 双 bug）：① `_get_version_dir(None)` 只认 `is_symlink()`，Windows 无 symlink 权限时 `_create_latest_link` fallback 出的 copytree 实体目录被忽略；② `_list_versions` 字典序排序，`v9_..` > `v104_..`（'9'>'1'），`versions[-1]` 指向 v9 老版本而非最新 v104。
- 修复：`is_symlink()` → `exists()`（symlink/copytree 都识别为 latest）；字典序 → 数值序（按 `v<num>_` 的 num 排序）。
- 真实数据验证 TensorRT-LLM 解析到 latest（ai_data.json 存在）；tests/storage 8 passed。
- changed_files: ["F:\\code\\evaluationagent\\src\\evaluator\\agents\\compare_agent.py","F:\\code\\evaluationagent\\src\\evaluator\\cli\\app.py","F:\\code\\evaluationagent\\src\\storage\\manager.py","F:\\code\\evaluationagent\\tests\\agents\\test_compare_agent.py","F:\\code\\evaluationagent\\tests\\storage\\__init__.py","F:\\code\\evaluationagent\\tests\\storage\\test_version_dir_prefix.py","F:\\code\\evaluationagent\\tests\\cli\\__init__.py","F:\\code\\evaluationagent\\tests\\cli\\test_compare_render.py"]
