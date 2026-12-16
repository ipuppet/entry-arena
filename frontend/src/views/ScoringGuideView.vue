<script setup>
const weightGroups = [
  { label: '数字、标点', units: 6 },
  { label: '小写字母', units: 7 },
  { label: '大写字母、符号', units: 9 },
  { label: '汉字等其他文字', units: 14 },
  { label: '其余字符', units: 7 },
]

const accuracyAnchors = [
  { accuracy: '≤50%', factor: '0' },
  { accuracy: '60%', factor: '6%' },
  { accuracy: '70%', factor: '22%' },
  { accuracy: '80%', factor: '45%' },
  { accuracy: '90%', factor: '70%' },
  { accuracy: '95%', factor: '85%' },
  { accuracy: '98%', factor: '95%' },
  { accuracy: '100%', factor: '100%' },
]
</script>

<template>
  <div class="scoring-guide">
    <div class="page-header">
      <div>
        <h1>计分说明</h1>
        <p>练习与比赛使用同一套综合评分，满分 100 分，同时考察录入速度与正确率。</p>
      </div>
      <div class="actions">
        <RouterLink class="btn btn-ghost" to="/">返回练习</RouterLink>
      </div>
    </div>

    <div class="card formula-card">
      <div class="formula">得分 = 100 × 速度系数 × 准确系数</div>
      <p class="muted">
        速度系数随加权速度提高而趋近 100%；准确系数按正确率分档折算，正确率不超过 50% 时不得分。
      </p>
    </div>

    <div class="guide-grid">
      <section class="card">
        <h2>速度系数</h2>
        <p>加权速度按字符难度折算，各类字符每字计以下加权单位（空白不计）：</p>
        <div class="weight-grid">
          <div v-for="group in weightGroups" :key="group.label" class="weight-item">
            <span>{{ group.label }}</span>
            <strong>{{ group.units }}</strong>
          </div>
        </div>
        <p>
          加权录入速度 = 加权单位数 ÷ 用时（分钟）。每个输入格最多计目标内容对应的加权单位，超出部分不计。
        </p>
        <div class="mini-formula">速度系数 = 1 − e<sup>−加权速度 / 800</sup></div>
        <p class="muted small">比赛的最低速度阈值另按未加权的字符/分钟统计（不计空白）。</p>
      </section>

      <section class="card">
        <h2>准确系数</h2>
        <p>
          每个输入格独立判定，与目标完全一致才算正确；正确率 = 正确项 ÷ 计分项。计分项从开头算到最后一个有非空白输入的格，其后的未完成项不计入。
        </p>
        <div class="anchor-grid">
          <div v-for="anchor in accuracyAnchors" :key="anchor.accuracy" class="anchor-item">
            <span>{{ anchor.accuracy }}</span>
            <strong>{{ anchor.factor }}</strong>
          </div>
        </div>
        <p class="muted small">每格上方为正确率，下方为准确系数；相邻分档之间按线性插值计算。</p>
      </section>
    </div>

    <div class="card threshold-card">
      <h2>比赛阈值</h2>
      <p>
        比赛可设置最低录入速度与最低正确率，任一未达到时最终得分记为 <strong>0 分</strong>，原始综合得分仍保留供查看。
      </p>
    </div>
  </div>
</template>

<style scoped>
.formula-card {
  margin-bottom: 14px;
  text-align: center;
}

.formula {
  font-family: var(--mono);
  font-size: 1.5rem;
  font-weight: 700;
  color: var(--primary-dark);
  margin-bottom: 4px;
}

.formula-card p {
  margin: 0;
  font-size: 0.86rem;
}

.guide-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(340px, 1fr));
  gap: 14px;
  margin-bottom: 14px;
}

.guide-grid h2,
.threshold-card h2 {
  font-size: 1.05rem;
}

.guide-grid p {
  font-size: 0.88rem;
  line-height: 1.65;
}

.weight-grid,
.anchor-grid {
  display: grid;
  gap: 8px;
  margin: 10px 0 12px;
}

.weight-grid {
  grid-template-columns: repeat(auto-fit, minmax(145px, 1fr));
}

.anchor-grid {
  grid-template-columns: repeat(8, minmax(46px, 1fr));
  overflow-x: auto;
}

.weight-item,
.anchor-item {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
  padding: 7px 6px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--surface-2);
  font-size: 0.78rem;
  text-align: center;
}

.weight-item {
  flex-direction: row;
  justify-content: space-between;
  font-size: 0.8rem;
}

.weight-item strong,
.anchor-item strong {
  font-family: var(--mono);
  font-variant-numeric: tabular-nums;
  color: var(--primary-dark);
}

.anchor-item span {
  color: var(--text-muted);
}

.mini-formula {
  display: inline-block;
  padding: 6px 12px;
  border-radius: 8px;
  background: var(--primary-soft);
  color: var(--primary-dark);
  font-family: var(--mono);
  font-size: 0.88rem;
  margin-bottom: 8px;
}

.threshold-card p {
  margin: 0;
  font-size: 0.88rem;
}
</style>
