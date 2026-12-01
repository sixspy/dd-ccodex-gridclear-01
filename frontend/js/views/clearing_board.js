export const clearingBoardView = `
<section class="view clearing-board" v-if="tab===0">
  <header class="view-head"><h2>出清看板</h2><p class="muted">边际电价、叠供阶梯与演算痕迹</p></header>
  <div class="toolbar">
    <select v-model.number="selectedPeriod" @change="loadPeriodBoard">
      <option v-for="p in periods" :key="p.id" :value="p.id">{{ p.trade_date }} {{ p.period_code }}</option>
    </select>
    <button class="btn accent" v-if="canDispatch" @click="doCloseGate">关申报闸</button>
    <button class="btn" v-if="canDispatch" @click="doFormalRun">正式出清</button>
    <button class="btn ghost" v-if="canDispatch" @click="doTrialRun">试算出清</button>
    <button class="btn" v-if="canDispatch" @click="doSealLatest">封存最近快照</button>
  </div>
  <div class="kpi-grid" v-if="board">
    <motion-card v-for="k in boardKpis" :key="k.label" :label="k.label" :value="k.value"/>
  </div>
  <div class="settle-window" v-if="board && board.settlement_window" :class="{ stale: !board.settlement_window.in_sync }">
    <h3>封存窗口对读</h3>
    <dl>
      <div><dt>治权快照</dt><dd>{{ board.settlement_window.governing_snapshot_id ?? '无' }}</dd></div>
      <div><dt>快照状态</dt><dd>{{ board.settlement_window.governing_status ?? '无' }}</dd></div>
      <div><dt>封存时刻</dt><dd>{{ board.settlement_window.sealed_at ?? '未封存' }}</dd></div>
      <div><dt>本窗口正式电量</dt><dd class="num">{{ board.settlement_window.formal_mwh_this_window }} MWh</dd></div>
      <div><dt>陈旧窗口电量</dt><dd class="num">{{ board.settlement_window.stale_formal_mwh }} MWh</dd></div>
      <div><dt>账实同步</dt><dd>{{ board.settlement_window.in_sync ? '同窗一致' : '未同窗，禁签收' }}</dd></div>
    </dl>
    <p class="muted" v-if="!board.settlement_window.in_sync">值班不得借角标代签收：草稿窗口的正式电量须以结算册正式区为准。</p>
  </div>
  <svg class="merit-svg" viewBox="0 0 480 200" v-if="meritPolyline">
    <polyline :points="meritPolyline" fill="none" stroke="#48f2b5" stroke-width="2"/>
  </svg>
  <table class="data-table"><thead><tr><th>时间</th><th>模式</th><th>边际价</th><th>出清量</th></tr></thead>
    <tbody><tr v-for="r in clearingRuns" :key="r.id"><td>{{r.created_at}}</td><td>{{r.run_mode}}</td><td class="num">{{r.marginal_price}}</td><td class="num">{{r.total_cleared_mwh}}</td></tr></tbody>
  </table>
</section>`;
