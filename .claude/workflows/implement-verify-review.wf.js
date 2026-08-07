export const meta = {
  name: 'implement-verify-review',
  description:
    '特性交付确定性核心段：实施→验证(四层黑盒门,while循环≤3)→独立review→收尾。由主 agent 在 session 段(方案定稿+实施文档落盘 docs/specs/)后用 Workflow(scriptPath=...) 触发。不依赖 skill/subagent 自动注册——角色指令从 .claude/agents/*.md 与 .claude/skills/*/SKILL.md 读取后贴给派生 subagent(agentType=general-purpose)。',
  phases: [
    { title: '实施' },
    { title: '验证' },
    { title: '评审' },
    { title: '收尾' },
  ],
}

// ===== 入参（触发时通过 args 传入）=====
// args.spec_doc   实施文档内容（或路径）
// args.feature    特性描述
// args.type       feature / bugfix / refactor
// args.spec_id    spec 标识，用于关联 docs/specs/<id>.md 与 docs/reviews/<id>.md
const spec = (args && (args.spec_doc || args.spec)) || ''
const feature = (args && args.feature) || ''
const changeType = (args && args.type) || 'feature'
const specId = (args && args.spec_id) || feature

// ===== 阶段一：实施 =====
phase('实施')
log(`[${changeType}] 实施开始：${feature}`)
const impl = await agent(
  [
    '你是 implementer（写码角色）。',
    '先 Read .claude/agents/implementer.md 作为角色指令并严格遵守硬红线',
    '（BaseAgent/safe_run/parallel_execute/返回 state 超集/并行节点不展开 **state/复用优先/不夹带范围外改动）。',
    '然后按以下实施文档落地代码 + 单测：',
    '---实施文档---',
    spec,
    '---',
    '注意：改高风险模块（state.py / main_graph.py / base_agent.py / cli/app.py / storage / llm / core/interrupt.py / skills 提取器）',
    '会被 guard hook 拦截；若被拦，停下回报，不要绕过（需先开 override）。',
  ].join('\n'),
  {
    phase: '实施',
    label: 'implementer',
    agentType: 'general-purpose',
    schema: {
      type: 'object',
      properties: {
        changed_files: { type: 'array', items: { type: 'string' } },
        summary: { type: 'string' },
        notes: { type: 'string' },
      },
      required: ['changed_files', 'summary'],
    },
  }
)

// ===== 阶段二：验证（while 循环直到四层黑盒门过，最多 3 次）=====
phase('验证')
const MAX_ATTEMPTS = 3
let verified = { passed: false, failures: [] }
let attempts = 0
while (!verified.passed && attempts < MAX_ATTEMPTS) {
  attempts++
  log(`验证 第 ${attempts}/${MAX_ATTEMPTS} 次`)
  verified = await agent(
    [
      '你是 verifier。Read .claude/skills/verify-eval-agent/SKILL.md 作为验证操作手册。',
      '对本次改动跑四层：',
      'L1(ruff check + format --check，mypy 可选)、L2(pytest)、',
      'L3 契约(safe_run grep 排除 base_agent.py 的 self.run / 状态契约 / 禁止事项速查表 / 双引擎对称 audit)、',
      'L4 全量黑盒门(graph.invoke + LLM mock cassette + 结构契约；不驱动交互式 CLI)。',
      '逐层给 PASS/FAIL，四层全过才 passed=true。',
      '改动文件：' + JSON.stringify(impl.changed_files),
    ].join('\n'),
    {
      phase: '验证',
      label: 'verify-' + attempts,
      agentType: 'general-purpose',
      schema: {
        type: 'object',
        properties: {
          passed: { type: 'boolean' },
          l1: { type: 'string' },
          l2: { type: 'string' },
          l3: { type: 'string' },
          l4: { type: 'string' },
          failures: { type: 'array', items: { type: 'string' } },
        },
        required: ['passed', 'failures'],
      },
    }
  )
  if (!verified.passed && attempts < MAX_ATTEMPTS) {
    await agent(
      [
        '你是 implementer。Read .claude/agents/implementer.md。',
        '验证失败，最小修复（一次只改一类问题，不顺手夹带）：',
        '失败项：' + JSON.stringify(verified.failures),
      ].join('\n'),
      { phase: '实施', label: 'fix-' + attempts, agentType: 'general-purpose' }
    )
  }
}
if (!verified.passed) {
  log(`⚠️ 黑盒门 ${MAX_ATTEMPTS} 次未过，退回人工介入`)
  return {
    status: 'blocked',
    reason: 'verify_failed',
    last_failures: verified.failures,
    changed_files: impl.changed_files,
  }
}

// ===== 阶段三：独立 review（maker/checker，独立上下文）=====
phase('评审')
const review = await agent(
  [
    '你是 code-reviewer（独立 reviewer，全新上下文，不假设 implementer 结论成立）。',
    'Read .claude/agents/code-reviewer.md 作为角色指令。',
    'review 本次改动：' + JSON.stringify(impl.changed_files),
    '逐条对照 CLAUDE.md 禁止事项速查表 + safe_run grep + 代码复用检查。',
    '给 verdict(pass/issues/fail) + 问题清单。',
  ].join('\n'),
  {
    phase: '评审',
    label: 'code-reviewer',
    agentType: 'general-purpose',
    schema: {
      type: 'object',
      properties: {
        verdict: { type: 'string', enum: ['pass', 'issues', 'fail'] },
        blockers: { type: 'array', items: { type: 'string' } },
        summary: { type: 'string' },
      },
      required: ['verdict'],
    },
  }
)
// review 报告落盘 docs/reviews/<spec_id>.md（产出契约 artifact，供 commit 门检查）
await agent(
  [
    '把以下 review 结论写入 docs/reviews/' + specId + '.md（目录不存在则创建，文件覆盖）：',
    '# Review: ' + feature,
    '- verdict: ' + review.verdict,
    '- blockers: ' + JSON.stringify(review.blockers),
    '- summary: ' + (review.summary || ''),
    '- changed_files: ' + JSON.stringify(impl.changed_files),
  ].join('\n'),
  { phase: '评审', label: 'write-review', agentType: 'general-purpose' }
)

// ===== 阶段四：收尾（doc-sync；commit 留给 session 触发产出契约门）=====
phase('收尾')
await agent(
  [
    '收尾 doc-sync：',
    '- 若 Agent 清单/状态字段变了，更新 ARCHITECTURE.md。',
    '- README 是否需同步；CHANGELOG 追加一条（= 后续 commit message）。',
    '本次改动：' + JSON.stringify(impl.changed_files) + '；review verdict: ' + review.verdict,
    '注意：git commit 由主 agent 在 session 里执行（会触发 commit 产出契约门：检查 docs/specs + 测试证据 + docs/reviews 齐全）。',
    '若过程踩坑，追加到 docs/pitfalls.md（症状/根因/修法）。',
  ].join('\n'),
  { phase: '收尾', label: 'doc-sync', agentType: 'general-purpose' }
)

return {
  status: review.verdict === 'fail' ? 'review_failed' : 'done',
  feature: feature,
  changed_files: impl.changed_files,
  verify: { l1: verified.l1, l2: verified.l2, l3: verified.l3, l4: verified.l4 },
  review_verdict: review.verdict,
  review_blockers: review.blockers,
}
