<script setup>
import { WEIGHT_GROUPS as weightGroups } from '../utils/scoringMeta'
</script>

<template>
  <div class="scoring-guide">
    <div class="page-header">
      <div>
        <h1>计分说明</h1>
        <p>练习与比赛满分均为 100 分，使用同一套「净正确工作量」评分：在用时内正确完成了多少有难度的工作。</p>
      </div>
      <div class="actions">
        <RouterLink class="btn btn-ghost" to="/">返回练习</RouterLink>
      </div>
    </div>

    <div class="card formula-card">
      <div class="formula">净加权速度 = 正确格难度加权单位之和 ÷ 用时（分钟）</div>
      <div class="formula">得分 = 100 × (1 − e<sup>−净加权速度 / 800</sup>)</div>
      <p class="muted">
        每个输入格与目标完全一致才算正确。只有正确格按目标内容的字符难度计入净加权单位；错误、空白和未完成的格都贡献 0。因此同样的用时下，正确完成的格越多、内容越难，得分越高。
      </p>
    </div>

    <div class="guide-grid">
      <section class="card">
        <h2>难度加权单位</h2>
        <p>每个正确格按目标内容的非空白字符计一次，各字符的加权单位如下：</p>
        <div class="weight-grid">
          <div v-for="group in weightGroups" :key="group.label" class="weight-item">
            <span>{{ group.label }}</span>
            <strong>{{ group.units }}</strong>
          </div>
        </div>
        <p class="muted small">
          空白字符不计。错误输入或超长内容不会贡献额外单位，也不能用更少的高权重字符冒充正确内容。
        </p>
      </section>

      <section class="card">
        <h2>为什么不再乘以准确系数和完成度？</h2>
        <p>
          正确率和完成度已经体现在「净正确工作量」里：答错或用时内没做完的格不产生单位，而答题时间仍会被消耗，分数自然下降，无需再乘一遍系数造成重复扣分。
        </p>
        <div class="mini-formula">速度系数 = 1 − e<sup>−净加权速度 / 800</sup></div>
        <p>
          曲线随净加权速度提高而趋向 100%，但增幅逐渐减小：约 800 加权单位/分钟对应 63.2 分，1600 对应 86.5 分。
          没有正确的净工作量时得 0 分；加权速度超过 6000 单位/分钟会被视为异常计时，速度系数按 0 计。
        </p>
      </section>

      <section class="card">
        <h2>完成度、正确率与比赛阈值</h2>
        <p>
          系统同时记录全题正确率（正确格 ÷ 全部格）和完成度（已填写非空白内容的格 ÷ 全部格），便于查看进度；两者本身不再作为得分乘数。
        </p>
        <p>
          比赛可另设最低净正确录入速度（正确输入的非空白字符/分钟）、最低正确率和最低完成度（默认 80%），作为资格门槛。正确率阈值使用截至最后一个非空白输入所在格的计分项计算，之后的未完成格不计入分母；中间留空或答错仍计入并判错。
        </p>
      </section>
    </div>

    <div class="card threshold-card">
      <h2>原始得分与最终得分</h2>
      <p>
        原始得分（raw_score）始终保留按正确格净工作量算出的 0–100 分。比赛未达到任一阈值时最终得分记为 <strong>0 分</strong>；达到全部阈值时最终得分等于原始得分。阈值是资格判断，不会在原始得分上再次相乘。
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
  font-size: 1.05rem;
  font-weight: 700;
  color: var(--primary-dark);
  margin-bottom: 6px;
}

.formula-card p {
  margin: 8px 0 0;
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

.weight-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(145px, 1fr));
  gap: 8px;
  margin: 10px 0 12px;
}

.weight-item {
  display: flex;
  flex-direction: row;
  justify-content: space-between;
  padding: 7px 6px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--surface-2);
  font-size: 0.8rem;
}

.weight-item strong {
  font-family: var(--mono);
  font-variant-numeric: tabular-nums;
  color: var(--primary-dark);
}

.mini-formula {
  display: inline-block;
  padding: 6px 12px;
  border-radius: 8px;
  background: var(--primary-soft);
  color: var(--primary-dark);
  font-family: var(--mono);
  font-size: 0.88rem;
  margin: 2px 0 8px;
}

.threshold-card p {
  margin: 0;
  font-size: 0.88rem;
}
</style>
