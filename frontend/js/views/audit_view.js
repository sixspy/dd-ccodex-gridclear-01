export const auditView = `
<section class="view audit" v-if="tab===9">
  <header class="view-head"><h2>操作审计</h2><p class="muted">关闸、出清、封存与结算留痕</p></header>
  <div class="toolbar">
    <select v-model="auditFilter">
      <option value="">全部动作</option>
      <option value="正式结算入账">正式结算入账</option>
      <option value="正式结算拒写">正式结算拒写</option>
      <option value="争用失败">争用失败</option>
      <option value="封存出清快照">封存出清快照</option>
    </select>
  </div>
  <ul class="audit-feed">
    <li v-for="a in visibleAuditRows" :key="a.id" :class="a.action === '正式结算拒写' || a.action === '争用失败' ? 'deny' : ''">
      <time>{{ a.created_at }}</time>
      <strong>{{ a.actor }}</strong>
      <span>{{ a.action }}</span>
      <code>{{ a.target }}</code>
      <code class="detail" v-if="a.detail_json">{{ a.detail_json }}</code>
    </li>
  </ul>
</section>`;
