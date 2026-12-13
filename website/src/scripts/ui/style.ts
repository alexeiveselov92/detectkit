// Styling for the `dtk ui` cockpit — a single injected <style data-dtk-ui>,
// scoped under the ROOT_CLASS ('dtk-ui') exactly like report.ts / tune.ts.
//
// Light/dark like the report and tune pages: every colour is a token from the
// shell's tokens.css (website/src/styles/tokens.css), never a hex here. Logs and
// the YAML/SQL editors use the always-dark --term-* surfaces. Status colour comes
// ONLY from the --st-* tokens (freshness dots, job status, quality warnings);
// everything else (chrome, borders, accents) uses the neutral/clay tokens.

export const ROOT_CLASS = 'dtk-ui';

let styleInjected = false;

export function injectStyle(): void {
  if (styleInjected) return;
  styleInjected = true;
  const css = `
.${ROOT_CLASS}{
  /* every colour comes from the shell's tokens.css (light/dark, RFC 0004) */
  display:block;min-height:100vh;background:var(--bg);color:var(--text);
  font-family:var(--sans);position:relative;
}
.${ROOT_CLASS} *{box-sizing:border-box;}
.${ROOT_CLASS} a{color:var(--clay-700);}
.${ROOT_CLASS}-root{max-width:1280px;margin:0 auto;padding:16px 20px 56px;display:flex;
  flex-direction:column;gap:16px;}
.dtk-ui-content{display:flex;flex-direction:column;gap:16px;}

/* --- header (sticky toolbar) --------------------------------------------------
   Pins the brand + window/run/new/jobs toolbar to the top of the viewport so it
   stays reachable while scrolling the metrics table. The document is the scroll
   container (no ancestor sets overflow), so top:0 pins to the viewport; the
   background matches the page so content scrolls cleanly beneath it. The
   negative top margin cancels the root's top padding (pins flush, same resting
   position as before) and the negative bottom margin cancels the root's flex
   gap, so no page-bg strip shows between the bar and the content sliding under
   it. The divider + shadow appear only once actually stuck (.stuck, toggled
   from ui.ts on scroll), so the bar looks unchanged at rest. */
.dtk-ui-header{position:sticky;top:0;z-index:30;background:var(--bg);
  display:flex;align-items:center;justify-content:space-between;gap:14px;flex-wrap:wrap;
  padding:14px 0;margin:-14px 0 -16px;border-bottom:1px solid transparent;
  transition:box-shadow 0.18s ease,border-color 0.18s ease;}
.dtk-ui-header.stuck{border-bottom-color:var(--border);
  box-shadow:0 10px 24px -18px var(--shadow);}
.dtk-ui-brand{display:flex;align-items:center;gap:9px;}
.dtk-ui-row.refreshing>td{opacity:.55;transition:opacity .2s;}
.dtk-mp-refreshing .dtk-mp-tile{opacity:.55;transition:opacity .2s;}
.dtk-inc-refreshing .dtk-inc-table,.dtk-inc-refreshing table{opacity:.55;transition:opacity .2s;}
.dtk-ui-brand-home{display:flex;align-items:center;gap:9px;color:inherit;text-decoration:none;border-radius:6px;}
.dtk-ui-brand-home:hover .dtk-ui-brand-name{color:var(--clay-700);}
.dtk-ui-brand-home:focus-visible{outline:2px solid var(--clay);outline-offset:3px;}
.dtk-ui-brand-dot{width:11px;height:11px;border-radius:3px;background:var(--clay);flex:0 0 auto;}
.dtk-ui-brand-name{font-family:var(--mono);font-size:14px;color:var(--text-strong);
  letter-spacing:-0.01em;}
.dtk-ui-brand-name b{font-weight:700;}
.dtk-ui-projectsel{font-family:var(--mono);font-size:14px;font-weight:700;color:var(--text-strong);
  background:var(--surface);border:1px solid var(--border);border-radius:6px;padding:3px 6px;
  cursor:pointer;}
.dtk-ev{display:flex;flex-direction:column;gap:12px;}
.dtk-ev-bar{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;}
.dtk-ev-count{font-family:var(--mono);font-size:12px;color:var(--muted);}
.dtk-ev-members{display:flex;gap:5px;flex-wrap:wrap;flex:1 1 300px;}
.dtk-ev-chip{display:inline-flex;align-items:center;gap:5px;border:1px solid var(--border);
  background:var(--surface);border-radius:999px;padding:2px 9px;font-family:var(--mono);font-size:11.5px;
  color:var(--text);cursor:pointer;}
.dtk-ev-chip:hover{border-color:var(--clay);}
.dtk-ev-chip.role-headline{font-weight:700;border-color:var(--clay);}
.dtk-ev-chip.nodata{border-style:dashed;}
.dtk-ev-role{color:var(--faint);font-size:10.5px;}
.dtk-ev-detail{width:100%;border-collapse:collapse;font-size:12px;margin-bottom:10px;}
.dtk-ev-detail th{text-align:left;font-family:var(--mono);font-size:10.5px;color:var(--faint);
  font-weight:500;padding:5px 8px;border-bottom:1px solid var(--border);}
.dtk-ev-detail td{padding:5px 8px;border-bottom:1px solid var(--border);color:var(--text);}
.dtk-ev-detail .mono,.dtk-ev .mono{font-family:var(--mono);}
.dtk-ev-cols{display:flex;gap:24px;flex-wrap:wrap;font-size:12px;color:var(--text);}
.dtk-ev-cols ul{margin:4px 0 0;padding-left:18px;}
.dtk-ev-h{font-weight:600;font-size:12px;}
.dtk-ev-muted{color:var(--faint);font-size:11.5px;}
.dtk-ev-link,.dtk-ev-jump{border:0;background:none;padding:0;font:inherit;color:var(--clay);cursor:pointer;}
.dtk-ev-link:hover,.dtk-ev-jump:hover{text-decoration:underline;}
.dtk-ev-jump{font-size:11px;}
.dtk-audit{min-width:900px;}
.dtk-audit td{font-size:12px;}
.dtk-audit th:nth-child(1){width:150px;}.dtk-audit th:nth-child(3){width:56px;}.dtk-audit th:nth-child(6){width:72px;}
.dtk-audit-detail{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;color:var(--muted);}
.dtk-audit-res{font-family:var(--mono);font-size:11px;padding:1px 6px;border-radius:9px;border:1px solid var(--border);}
.dtk-audit-res.ok{color:var(--st-recovery-text);}.dtk-audit-res.warn{color:var(--st-nodata-text);}.dtk-audit-res.bad{color:var(--st-anomaly-text);}
.dtk-fam-dot{width:7px;height:7px;border-radius:50%;background:var(--border);flex:0 0 auto;}
.dtk-fam-dot.st-alerting,.dtk-fam-dot.st-error{background:var(--st-anomaly);}
.dtk-fam-dot.st-noisy,.dtk-fam-dot.st-stale{background:var(--st-nodata);}
.dtk-fam-dot.st-ok{background:var(--st-recovery);}
.dtk-fam-dot.st-quiet,.dtk-fam-dot.st-no_data,.dtk-fam-dot.st-disabled{background:var(--faint);}
.dtk-ui-related{display:flex;align-items:center;gap:6px;flex-wrap:wrap;padding:8px 16px;border-bottom:1px solid var(--border);font-size:12px;}
.dtk-ui-related[hidden]{display:none;}
.dtk-ui-related-h{font-weight:700;font-size:12px;margin-right:4px;}
.dtk-ev-chip.rel-lineage{border-color:var(--clay);}
.dtk-ev-chip.rel-derived{border-style:dashed;}
@media (max-width:640px){.dtk-ev-detail{display:block;overflow-x:auto;}}

/* --- the four places (RFC 0004 phase 2) ------------------------------------- */
.dtk-ev-toggles{display:flex;gap:6px;flex-wrap:wrap;}
.dtk-ui-empty code{font-family:var(--mono);font-size:11px;}
.dtk-ui-nav{display:flex;gap:2px;flex:1 1 auto;margin-left:10px;}
.dtk-ui-nav-btn{border:0;background:transparent;color:var(--muted);font:inherit;font-size:13.5px;
  padding:7px 11px;border-radius:7px;cursor:pointer;position:relative;}
.dtk-ui-nav-btn:hover{color:var(--text-strong);background:var(--surface-2);}
.dtk-ui-nav-btn.on{color:var(--text-strong);font-weight:600;}
.dtk-ui-nav-btn.on::after{content:'';position:absolute;left:11px;right:11px;bottom:-1px;height:2px;
  border-radius:2px;background:var(--clay);}
.dtk-place-head{display:flex;flex-direction:column;gap:4px;margin-top:6px;}
.dtk-place-bar{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;flex-wrap:wrap;}
.dtk-place-bar .dtk-place-head{margin-top:0;}
.dtk-range{position:relative;display:flex;align-items:center;gap:4px;flex-wrap:wrap;}
.dtk-range button{font:inherit;font-size:12.5px;color:var(--text);background:var(--surface);
  border:1px solid var(--border);border-radius:7px;padding:5px 9px;cursor:pointer;line-height:1.2;}
.dtk-range button:hover:not(:disabled){border-color:var(--border-strong);color:var(--text-strong);}
.dtk-range button:disabled{opacity:.45;cursor:default;}
.dtk-range-step{font-size:15px !important;padding:3px 9px !important;}
.dtk-range-btn{display:inline-flex;align-items:center;gap:8px;font-weight:600;}
.dtk-range-words{font-variant-numeric:tabular-nums;white-space:nowrap;}
.dtk-range-caret{color:var(--faint);font-size:10px;}
.dtk-range-live{display:inline-flex;align-items:center;gap:6px;color:var(--muted) !important;}
.dtk-range-live.on{color:var(--st-recovery-text) !important;border-color:transparent !important;background:transparent !important;cursor:default !important;}
.dtk-range-dot{width:7px;height:7px;border-radius:50%;background:var(--st-recovery);
  box-shadow:0 0 0 3px color-mix(in srgb,var(--st-recovery) 25%,transparent);}
.dtk-range-pop{position:absolute;right:0;top:calc(100% + 6px);z-index:40;width:340px;max-width:calc(100vw - 32px);
  background:var(--surface);border:1px solid var(--border-strong);border-radius:10px;box-shadow:0 10px 28px var(--shadow);
  padding:12px;display:flex;flex-direction:column;gap:12px;}
.dtk-range-pop[hidden]{display:none;}
.dtk-range-sec{display:flex;flex-direction:column;gap:6px;}
.dtk-range-h{font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:var(--faint);font-weight:600;}
.dtk-range-quick{display:flex;flex-wrap:wrap;gap:4px;}
.dtk-range-quick button{padding:4px 8px !important;font-family:var(--mono);font-size:12px !important;}
.dtk-range-quick button.on{background:var(--clay) !important;color:var(--on-clay) !important;border-color:var(--clay) !important;}
.dtk-range-ctx{display:flex !important;flex-direction:column;align-items:flex-start;gap:2px;text-align:left;
  border-color:var(--clay) !important;}
.dtk-range-ctx span{color:var(--muted);font-weight:400;font-size:12px;}
.dtk-range-input{width:100%;box-sizing:border-box;font:inherit;font-size:13px;color:var(--text);background:var(--bg);
  border:1px solid var(--border);border-radius:7px;padding:6px 8px;}
.dtk-range-input:focus{outline:2px solid var(--clay);outline-offset:-1px;}
.dtk-range-ft{display:grid !important;grid-template-columns:1fr 1fr auto;gap:6px;align-items:end;}
.dtk-range-ft label{display:flex;flex-direction:column;gap:4px;font-size:11px;color:var(--faint);}
.dtk-range-apply{background:var(--clay) !important;color:var(--on-clay) !important;border-color:var(--clay) !important;font-weight:600;}
.dtk-range-recent{text-align:left;}
.dtk-range-err{color:var(--st-anomaly-text);font-size:12px;}
.dtk-range-note{color:var(--faint);font-size:11px;}

.dtk-place-h1{margin:0;font-size:22px;line-height:1.2;font-weight:700;color:var(--text-strong);letter-spacing:-0.01em;}
.dtk-place-purpose{margin:0;color:var(--muted);font-size:13.5px;max-width:760px;line-height:1.45;}
.dtk-inc-muted{color:var(--muted);font-size:12px;}
.dtk-inc-lead{color:var(--muted);font-size:12.5px;line-height:1.45;margin:2px 0 8px;}
.dtk-inc-lead code,.dtk-rel code,.dtk-act code{font-family:var(--mono);font-size:11.5px;}
.dtk-inc-check{display:inline-flex;align-items:center;gap:6px;font-size:12.5px;color:var(--muted);cursor:pointer;}
.dtk-inc-table{min-width:820px;}
.dtk-inc-table th:nth-child(1){width:110px;}.dtk-inc-table th:nth-child(3),.dtk-inc-table th:nth-child(4){width:84px;}
.dtk-inc-table th:nth-child(5){width:230px;}
.dtk-inc-day td{background:var(--surface-2);font-size:11.5px;font-weight:600;color:var(--muted);
  padding:6px 12px;letter-spacing:0.02em;}
.dtk-inc-row{cursor:pointer;}
.dtk-inc-row:hover td,.dtk-inc-row.open td{background:var(--surface-2);}
.dtk-inc-row.blip td{color:var(--muted);}
.dtk-inc-row td{vertical-align:top;padding-top:10px;padding-bottom:10px;}
.dtk-inc-title{display:flex;align-items:baseline;gap:6px;}
.dtk-inc-chev{color:var(--faint);font-size:10px;width:10px;flex:0 0 auto;}
.dtk-inc-name{font-family:var(--mono);font-weight:600;color:var(--text-strong);}
.dtk-inc-members{display:flex;flex-wrap:wrap;gap:5px;margin:6px 0 0 16px;}
.dtk-inc-member{display:inline-flex;align-items:center;gap:6px;border:1px solid var(--border);
  background:var(--surface);color:var(--text);border-radius:6px;padding:2px 7px;font-size:11.5px;cursor:pointer;}
.dtk-inc-member:hover{border-color:var(--clay);}
.dtk-inc-member.nodata{border-style:dashed;}
.dtk-inc-dev{font-family:var(--mono);font-weight:600;color:var(--st-anomaly-text);}
.dtk-inc-member.nodata .dtk-inc-dev{color:var(--st-nodata-text);font-weight:400;}
.dtk-inc-st{display:inline-block;font-size:11.5px;font-weight:600;padding:2px 8px;border-radius:10px;
  border:1px solid var(--border);white-space:nowrap;}
.dtk-inc-st.live{color:var(--st-anomaly-text);border-color:var(--st-anomaly);}
.dtk-inc-st.live::before{content:'';display:inline-block;width:7px;height:7px;border-radius:50%;
  background:var(--st-anomaly);margin-right:6px;vertical-align:1px;}
.dtk-inc-st.over{color:var(--muted);}
.dtk-inc-st.blip{color:var(--faint);font-weight:400;}
.dtk-inc-sent{font-size:12.5px;color:var(--text);}
.dtk-inc-detail > td{background:var(--surface-2);padding:4px 16px 16px 30px;}
.dtk-inc-sec{margin-top:12px;}
.dtk-inc-sec-h{display:flex;align-items:center;gap:8px;font-weight:700;font-size:13.5px;color:var(--text-strong);}
.dtk-inc-num{display:inline-flex;align-items:center;justify-content:center;width:20px;height:20px;border-radius:50%;
  background:var(--clay);color:var(--on-clay);font-size:11px;font-weight:700;}
.dtk-inc-sec .dtk-ev-detail{background:var(--surface);border:1px solid var(--border);border-radius:8px;}
.dtk-inc-log{list-style:none;margin:0;padding:0;border-left:2px solid var(--border);margin-left:9px;}
.dtk-inc-log li{display:flex;gap:12px;padding:5px 0 7px 14px;position:relative;font-size:12.5px;color:var(--text);}
.dtk-inc-log li::before{content:'';position:absolute;left:-6px;top:10px;width:10px;height:10px;border-radius:50%;
  background:var(--surface);border:2px solid var(--clay);}
.dtk-inc-at{color:var(--muted);font-size:11.5px;min-width:86px;padding-top:1px;}
.dtk-inc-why{color:var(--muted);font-size:12px;margin-top:2px;}
.dtk-inc-near{margin:0;padding-left:18px;font-size:12.5px;line-height:1.7;}
.dtk-rel-tabs{display:flex;align-items:flex-end;justify-content:space-between;gap:10px;flex-wrap:wrap;
  border-bottom:1px solid var(--border);}
.dtk-rel-tablist{display:flex;gap:2px;flex-wrap:wrap;}
.dtk-rel-tab{border:0;background:transparent;color:var(--muted);font:inherit;font-size:13px;padding:8px 12px;
  cursor:pointer;border-bottom:2px solid transparent;margin-bottom:-1px;}
.dtk-rel-tab:hover{color:var(--text-strong);}
.dtk-rel-tab.on{color:var(--text-strong);font-weight:600;border-bottom-color:var(--clay);}
.dtk-rel-count{font-family:var(--mono);font-size:11px;color:var(--faint);margin-left:3px;}
.dtk-rel-tabs .dtk-rel-check{margin-bottom:6px;font-size:12px;padding:5px 10px;flex:0 0 auto;width:auto;}
.dtk-inc-move{white-space:nowrap;}
.dtk-inc-sec .dtk-ev-detail td{white-space:nowrap;}
.dtk-inc-sec .dtk-ev-detail td:nth-child(2){white-space:normal;}
.dtk-rel-effects{display:flex;align-items:center;gap:8px;flex-wrap:wrap;font-size:12.5px;color:var(--muted);}
.dtk-rel-eff{font-size:11.5px;border:1px solid var(--border);border-radius:10px;padding:1px 8px;}
.dtk-rel-eff.yes b{color:var(--st-recovery-text);}
.dtk-rel-eff.no b{color:var(--faint);}
.dtk-rel-md{display:grid;grid-template-columns:minmax(220px,300px) 1fr;gap:16px;align-items:start;}
.dtk-rel-list{display:flex;flex-direction:column;border:1px solid var(--border);border-radius:10px;
  background:var(--surface);overflow:hidden;}
.dtk-rel-fam{display:flex;flex-direction:column;gap:3px;text-align:left;border:0;background:transparent;
  color:var(--text);font:inherit;padding:9px 12px;cursor:pointer;border-left:3px solid transparent;}
.dtk-rel-fam + .dtk-rel-fam{border-top:1px solid var(--border);}
.dtk-rel-fam:hover{background:var(--surface-2);}
.dtk-rel-fam.on{background:var(--surface-2);border-left-color:var(--clay);}
.dtk-rel-fam-name{font-weight:600;font-size:12.5px;}
.dtk-rel-fam-meta{font-size:11.5px;color:var(--muted);}
.dtk-rel-found{color:var(--clay-700);}
.dtk-rel-tree{border:1px solid var(--border);border-radius:10px;background:var(--surface);padding:12px 14px;
  display:flex;flex-direction:column;gap:2px;}
.dtk-rel-tree-h{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap;margin-bottom:6px;font-weight:700;color:var(--text-strong);}
.dtk-rel-node{display:flex;align-items:center;gap:10px;padding:4px 0;flex-wrap:wrap;}
.dtk-rel-node.lvl1{padding-left:22px;}.dtk-rel-node.lvl2{padding-left:44px;}.dtk-rel-node.lvl3{padding-left:66px;}
.dtk-rel-node.lvl1::before,.dtk-rel-node.lvl2::before,.dtk-rel-node.lvl3::before{content:'└';color:var(--faint);
  font-family:var(--mono);margin-right:-4px;}
.dtk-rel-slice{font-family:var(--mono);font-size:11.5px;color:var(--muted);}
.dtk-rel-metric{display:inline-flex;align-items:center;gap:6px;border:0;background:transparent;font:inherit;
  font-size:12.5px;color:var(--text);cursor:pointer;padding:2px 4px;border-radius:5px;}
.dtk-rel-metric:hover{background:var(--surface-2);color:var(--clay-700);}
.dtk-rel-st{font-size:11px;font-weight:600;color:var(--muted);}
.dtk-rel-st.st-alerting,.dtk-rel-st.st-error{color:var(--st-anomaly-text);}
.dtk-rel-st.st-noisy,.dtk-rel-st.st-stale{color:var(--st-nodata-text);}
.dtk-rel-finding{border:1px dashed var(--border-strong);border-radius:8px;padding:8px 10px;margin-top:8px;
  display:flex;align-items:center;gap:6px;flex-wrap:wrap;}
.dtk-rel-why{flex:1 0 100%;font-size:12px;color:var(--muted);line-height:1.45;}
.dtk-rel-rows{border:1px solid var(--border);border-radius:10px;background:var(--surface);}
.dtk-rel-row{display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:8px 12px;font-size:12.5px;}
.dtk-rel-row + .dtk-rel-row{border-top:1px solid var(--border);}
.dtk-rel-key{min-width:240px;font-size:12px;color:var(--text-strong);}
.dtk-rel-metrics{display:flex;flex-wrap:wrap;gap:4px;}
.dtk-rel-quiet{font-size:12px;color:var(--muted);margin-top:10px;line-height:1.45;}
.dtk-rel-sub{font-weight:700;font-size:13px;margin-top:16px;color:var(--text-strong);}
.dtk-act-sec{display:flex;flex-direction:column;}
.dtk-act-sec + .dtk-act-sec{margin-top:8px;}
.dtk-act-h{font-weight:700;font-size:14px;color:var(--text-strong);}
.dtk-act-table{min-width:720px;}
.dtk-act-kind{font-family:var(--mono);font-size:11px;border:1px solid var(--border);border-radius:5px;padding:0 5px;color:var(--muted);}
.dtk-act-actions{display:inline-flex;gap:6px;align-items:center;}
.dtk-audit-res.run{color:var(--clay-700);}
.dtk-act .dtk-ev{gap:8px;}
@media (max-width:860px){.dtk-rel-md{grid-template-columns:1fr;}.dtk-ui-nav{order:3;flex-basis:100%;margin-left:0;overflow-x:auto;
  overflow-y:hidden;scrollbar-width:none;}.dtk-ui-nav::-webkit-scrollbar{display:none;}
  .dtk-ui-nav-btn.on::after{bottom:0;}}
@media (max-width:640px){.dtk-rel-key{min-width:0;}}
.dtk-ui-readonly{font-family:var(--mono);font-size:11px;white-space:nowrap;color:var(--faint);border:1px solid var(--border);
  border-radius:999px;padding:2px 8px;}
.dtk-ui-header-right{display:flex;align-items:center;gap:10px;flex-wrap:wrap;}
.dtk-ui-seg{display:flex;gap:3px;background:var(--surface);border:1px solid var(--border);
  border-radius:8px;padding:3px;}
.dtk-ui-seg-btn{border:0;background:transparent;color:var(--faint);font-family:var(--mono);
  font-size:11.5px;padding:5px 10px;border-radius:6px;cursor:pointer;white-space:nowrap;}
.dtk-ui-seg-btn:hover{color:var(--text);}
.dtk-ui-seg-btn.on{background:var(--clay);color:var(--on-clay);font-weight:600;}
.dtk-ui-iconbtn{border:1px solid var(--border);background:var(--surface);color:var(--text);
  border-radius:8px;width:32px;height:32px;display:inline-flex;align-items:center;
  justify-content:center;cursor:pointer;font-size:14px;line-height:1;}
.dtk-ui-iconbtn:hover{border-color:var(--clay);color:#fff;background:var(--clay-700);}
.dtk-ui-iconbtn.spinning{animation:dtk-ui-spin 0.8s linear infinite;}
@keyframes dtk-ui-spin{to{transform:rotate(360deg);}}
.dtk-ui-runbtn{border:0;background:var(--clay);color:#fff;font-family:var(--sans);
  font-size:13px;font-weight:600;padding:8px 15px;border-radius:8px;cursor:pointer;}
.dtk-ui-runbtn:hover{background:var(--clay-700);}
.dtk-ui-newbtn{border:1px solid var(--clay);background:transparent;color:var(--clay);
  font-family:var(--sans);font-size:13px;font-weight:600;padding:8px 15px;border-radius:8px;
  cursor:pointer;}
.dtk-ui-newbtn:hover{background:rgba(209,91,54,0.12);}
.dtk-ui-jobschip{display:inline-flex;align-items:center;gap:7px;border:1px solid var(--border);
  background:var(--surface);color:var(--faint);font-family:var(--mono);font-size:11.5px;
  padding:6px 12px;border-radius:999px;cursor:pointer;white-space:nowrap;}
.dtk-ui-jobschip:hover{border-color:var(--clay);}
.dtk-ui-jobschip-dot{width:7px;height:7px;border-radius:50%;background:var(--faint);flex:0 0 auto;}
.dtk-ui-jobschip.running .dtk-ui-jobschip-dot{background:var(--clay);
  animation:dtk-ui-pulse 1.2s ease-in-out infinite;}
.dtk-ui-jobschip.running{color:var(--text);border-color:var(--clay);}
@keyframes dtk-ui-pulse{0%,100%{opacity:1;}50%{opacity:0.35;}}
.dtk-ui-progresschip{font-family:var(--mono);font-size:11.5px;color:var(--faint);
  white-space:nowrap;}

/* --- banner / empty ------------------------------------------------------ */
.dtk-ui-banner{display:flex;align-items:center;justify-content:space-between;gap:12px;
  background:rgba(214,50,50,0.1);border:1px solid rgba(214,50,50,0.4);border-radius:10px;
  padding:11px 14px;color:var(--text);font-size:13px;}
.dtk-ui-banner-retry{border:1px solid var(--st-anomaly);background:transparent;color:var(--st-anomaly-text);
  border-radius:7px;padding:6px 13px;font-family:var(--sans);font-size:12.5px;cursor:pointer;
  flex:0 0 auto;}
.dtk-ui-banner-retry:hover{background:rgba(214,50,50,0.15);}
.dtk-ui-empty{padding:60px 20px;text-align:center;color:var(--faint);font-size:14px;}

/* --- stat tiles ----------------------------------------------------------- */
.dtk-ui-tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;}
.dtk-ui-tile{background:var(--surface);border:1px solid var(--border);border-radius:10px;
  padding:12px 14px;display:flex;flex-direction:column;gap:3px;}
.dtk-ui-tile-val{font-family:var(--mono);font-size:23px;font-weight:700;color:var(--text-strong);
  line-height:1.1;}
.dtk-ui-tile-label{font-family:var(--mono);font-size:10.5px;color:var(--faint);
  text-transform:uppercase;letter-spacing:0.06em;}
.dtk-ui-tile-sub{font-size:11.5px;color:var(--muted);font-family:var(--mono);}
.dtk-ui-tile-sub.warn{color:var(--st-nodata-text);font-weight:600;}
.dtk-ui-tile.err .dtk-ui-tile-val{color:var(--st-anomaly-text);}

/* --- tag rollup strip ------------------------------------------------------ */
.dtk-ui-tags{display:flex;flex-wrap:wrap;gap:7px;}
.dtk-ui-tag{display:inline-flex;align-items:center;gap:6px;padding:5px 11px;background:var(--surface);
  border:1px solid var(--border);border-radius:999px;font-size:11.5px;color:var(--muted);
  cursor:pointer;font-family:var(--mono);}
.dtk-ui-tag:hover{border-color:var(--clay);color:var(--text);}
.dtk-ui-tag.on{background:var(--clay);border-color:var(--clay);color:#fff;}
.dtk-ui-tag-name{font-weight:600;}
.dtk-ui-tag.on .dtk-ui-tag-name{color:#fff;}
.dtk-ui-tag-n{color:var(--text);}
.dtk-ui-tag.on .dtk-ui-tag-n,.dtk-ui-tag.on .dtk-ui-tag-sub{color:rgba(255,255,255,0.85);}
.dtk-ui-tag-sub{color:var(--faint);}

/* --- metrics table --------------------------------------------------------- */
.dtk-ui-table-wrap{background:var(--surface);border:1px solid var(--border);border-radius:12px;
  overflow:hidden;overflow-x:auto;}
.dtk-ui-group + .dtk-ui-group{border-top:1px solid var(--border);}
.dtk-ui-group-head{display:flex;align-items:baseline;justify-content:space-between;gap:10px;
  padding:9px 14px;background:var(--surface-2);}
.dtk-ui-group-name{font-family:var(--mono);font-size:11.5px;color:var(--text);font-weight:600;}
.dtk-ui-group-sub{font-family:var(--mono);font-size:11px;color:var(--faint);}
/* table-layout:fixed + the <colgroup> in table.ts pin every column to the same
   width in every group, so the blocks line up regardless of each block's
   longest metric name; min-width keeps the columns usable on a narrow viewport
   (the wrap scrolls horizontally instead of squeezing the Name column to zero). */
.dtk-ui-table{width:100%;min-width:1040px;table-layout:fixed;border-collapse:collapse;
  font-size:12.5px;}
.dtk-ui-table thead th{text-align:left;padding:8px 12px;font-family:var(--mono);font-size:10.5px;
  color:var(--faint);text-transform:uppercase;letter-spacing:0.05em;font-weight:600;
  border-bottom:1px solid var(--border);white-space:nowrap;}
.dtk-ui-th{cursor:pointer;user-select:none;}
.dtk-ui-th:hover{color:var(--text);}
.dtk-ui-th-arrow{margin-left:5px;color:var(--clay);}
.dtk-ui-table td{padding:7px 12px;border-bottom:1px solid var(--border);vertical-align:middle;
  color:var(--text);}
.dtk-ui-row:last-child td{border-bottom:0;}
.dtk-ui-row:hover{background:var(--surface-2);}
.dtk-ui-row.disabled{opacity:0.5;}
.dtk-ui-row.errored{background:rgba(214,50,50,0.05);}
.dtk-ui-row.pending{opacity:0.7;}
.dtk-ui-pending{font-family:var(--mono);color:var(--faint);}
.dtk-ui-dotcell{width:14px;}
.dtk-ui-dot{width:9px;height:9px;border-radius:50%;display:inline-block;cursor:help;}
/* Name is the one flexible column (no <col> width) — bound its content so a
   long snake_case identifier wraps inside the cell instead of widening the
   column and shoving the action buttons off the right edge. */
.dtk-ui-namecell{overflow-wrap:anywhere;}
.dtk-ui-name{font-weight:600;color:var(--text-strong);}
.dtk-ui-err-badge{color:var(--st-anomaly-text);margin-left:6px;cursor:help;font-weight:700;}
.dtk-ui-stalechip{font-family:var(--mono);font-size:9.5px;color:var(--st-nodata-text);
  border:1px solid var(--st-nodata);border-radius:5px;padding:1px 5px;margin-left:6px;
  cursor:help;white-space:nowrap;vertical-align:1px;}
.dtk-ui-tagchips{display:flex;flex-wrap:wrap;gap:4px;margin-top:2px;}
.dtk-ui-tagchip{font-family:var(--mono);font-size:9.5px;color:var(--faint);
  background:var(--surface-2);border:1px solid var(--border);border-radius:5px;padding:1px 5px;}
.dtk-ui-interval{font-family:var(--mono);color:var(--muted);white-space:nowrap;}
.dtk-ui-sparkcell{width:150px;}
.dtk-ui-spark-empty{font-family:var(--mono);font-size:10.5px;color:var(--faint);font-style:italic;}
.dtk-ui-spark-loading{font-family:var(--mono);font-size:10.5px;color:var(--faint);font-style:italic;
  animation:dtk-ui-pulse 1.2s ease-in-out infinite;}
.dtk-ui-alertscell{white-space:nowrap;}
.dtk-ui-alerts-n{font-family:var(--mono);color:var(--text);}
.dtk-ui-alerts-n.hasany{font-weight:700;color:var(--text-strong);}
.dtk-ui-alerts-n.overbudget{color:var(--st-anomaly-text);}
.dtk-ui-alerts-sub{font-family:var(--mono);font-size:10.5px;color:var(--faint);margin-left:5px;}
.dtk-ui-lastalert{font-family:var(--mono);font-size:11.5px;color:var(--muted);white-space:nowrap;}
.dtk-ui-rate{font-family:var(--mono);color:var(--text);white-space:nowrap;}
.dtk-ui-status{display:inline-block;font-family:var(--mono);font-size:11px;font-weight:600;
  padding:1px 8px;border-radius:999px;border:1px solid currentColor;cursor:help;white-space:nowrap;}
.dtk-ui-status.st-alerting,.dtk-ui-status.st-error{color:var(--st-anomaly-text);background:rgba(214,50,50,0.10);}
.dtk-ui-status.st-noisy,.dtk-ui-status.st-stale{color:var(--st-nodata-text);background:rgba(240,173,78,0.12);}
.dtk-ui-status.st-ok{color:var(--st-recovery-text);background:rgba(54,166,79,0.10);}
.dtk-ui-status.st-quiet,.dtk-ui-status.st-no_data,.dtk-ui-status.st-disabled{color:var(--faint);}
.dtk-ui-status-sub{margin-top:2px;font-size:10.5px;}
.dtk-ui-quality{white-space:nowrap;cursor:help;}
.dtk-ui-quality-chip{font-family:var(--mono);font-size:11px;color:var(--muted);}
.dtk-ui-quality-chip b{color:var(--text);font-weight:600;}
.dtk-ui-quality.empty{color:var(--faint);}
.dtk-ui-lock{font-family:var(--mono);font-size:9px;letter-spacing:0.04em;color:var(--st-nodata-text);
  border:1px solid var(--st-nodata);border-radius:4px;padding:1px 5px;cursor:help;}
.dtk-ui-actionscell{white-space:nowrap;text-align:right;}
.dtk-ui-actionbtn{border:1px solid var(--border);background:transparent;color:var(--muted);
  font-family:var(--sans);font-size:11px;padding:4px 9px;border-radius:6px;cursor:pointer;
  margin-left:5px;}
.dtk-ui-actionbtn:hover{border-color:var(--clay);color:var(--text);}

/* --- detail overlay --------------------------------------------------------- */
.dtk-ui-overlay{position:fixed;inset:0;background:var(--scrim);z-index:50;display:flex;
  align-items:center;justify-content:center;padding:24px;}
.dtk-ui-overlay-modal{width:100%;height:100%;max-width:1500px;background:var(--surface);
  border:1px solid var(--border);border-radius:12px;display:flex;flex-direction:column;
  overflow:hidden;box-shadow:0 30px 80px -20px var(--shadow);}
.dtk-ui-overlay-head{display:flex;align-items:center;justify-content:space-between;gap:12px;
  padding:11px 16px;border-bottom:1px solid var(--border);background:var(--surface-2);flex:0 0 auto;}
.dtk-ui-overlay-title{font-family:var(--mono);font-size:13.5px;color:var(--text-strong);
  font-weight:700;}
.dtk-ui-overlay-sub{font-family:var(--mono);font-size:11px;color:var(--faint);margin-left:8px;}
.dtk-ui-overlay-actions{display:flex;align-items:center;gap:8px;}
.dtk-ui-overlay-close{border:1px solid var(--border);background:transparent;color:var(--muted);
  border-radius:7px;width:30px;height:30px;cursor:pointer;font-size:14px;}
.dtk-ui-overlay-close:hover{border-color:var(--st-anomaly);color:var(--st-anomaly-text);}
/* confirm strip for the detail overlay's "Clean stale" action — sits between
   the overlay head and the report iframe, amber like the other warning surfaces */
.dtk-ui-cleanstrip{display:flex;align-items:center;justify-content:space-between;gap:12px;
  flex-wrap:wrap;padding:10px 16px;border-bottom:1px solid var(--border);
  background:rgba(240,173,78,0.08);flex:0 0 auto;}
.dtk-ui-cleanstrip-text{font-size:12.5px;color:var(--text);max-width:900px;}
.dtk-ui-cleanstrip-text b{color:var(--st-nodata-text);}
.dtk-ui-cleanstrip-warn{color:var(--st-nodata-text);font-size:11.5px;margin-top:3px;}
.dtk-ui-cleanstrip-actions{display:flex;align-items:center;gap:8px;flex:0 0 auto;}
.dtk-ui-cleanstrip .dtk-ui-btn{flex:0 0 auto;padding:6px 12px;font-size:12px;}
.dtk-ui-overlay-body{flex:1;min-height:0;position:relative;background:var(--bg);}
.dtk-ui-overlay-body iframe{width:100%;height:100%;border:0;display:block;background:var(--bg);}
.dtk-ui-overlay-loading{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;
  gap:10px;color:var(--term-text);font-family:var(--mono);font-size:13px;}
.dtk-ui-overlay-loading b{color:var(--clay);font-weight:600;}
.dtk-ui-overlay-spinner{width:14px;height:14px;border-radius:50%;border:2px solid var(--term-border);
  border-top-color:var(--clay);animation:dtk-ui-spin 0.8s linear infinite;flex:none;}
@keyframes dtk-ui-spin{to{transform:rotate(360deg);}}

/* --- metric editor overlay ---------------------------------------------------
   Reuses .dtk-ui-overlay (backdrop) / .dtk-ui-overlay-modal (sizing/chrome) from
   the detail overlay above; everything inside gets its own dtk-ui-editor-*
   classes since the body is a form + textarea rather than a report iframe. */
.dtk-ui-overlay-modal.dtk-ui-editor-modal{max-width:1360px;}
.dtk-ui-editor-panes{flex:1;min-height:0;display:flex;flex-direction:column;}
.dtk-ui-editor-panes > .dtk-ui-form{flex:1;min-height:0;}
.dtk-ui-editor-note{font-size:11px;color:var(--faint);font-style:italic;flex:0 0 auto;}
.dtk-ui-editor-head{display:flex;align-items:center;justify-content:space-between;gap:12px;
  padding:11px 16px;border-bottom:1px solid var(--border);background:var(--surface-2);flex:0 0 auto;}
.dtk-ui-editor-titlewrap{display:flex;align-items:baseline;gap:9px;flex-wrap:wrap;min-width:0;}
.dtk-ui-editor-title{font-family:var(--mono);font-size:13.5px;color:var(--text-strong);
  font-weight:700;white-space:nowrap;}
.dtk-ui-editor-sub{font-family:var(--mono);font-size:11px;color:var(--faint);}
.dtk-ui-editor-body{flex:1;min-height:0;display:flex;flex-direction:column;gap:10px;
  padding:14px 16px;overflow-y:auto;background:var(--surface);}
.dtk-ui-editor-field{display:flex;flex-direction:column;gap:5px;flex:0 0 auto;}
.dtk-ui-editor-hint{font-size:11px;color:var(--faint);}
.dtk-ui-editor-textarea{flex:1;min-height:320px;background:var(--term-bg);color:var(--term-text);
  border:1px solid var(--term-border);border-radius:9px;padding:12px 14px;font-family:var(--mono);
  font-size:12.5px;line-height:1.55;resize:none;tab-size:2;white-space:pre;overflow:auto;}
.dtk-ui-editor-textarea:focus{outline:none;border-color:var(--clay);}
.dtk-ui-editor-error{flex:0 0 auto;margin:0 16px 12px;padding:10px 12px;
  background:rgba(214,50,50,0.1);border:1px solid rgba(214,50,50,0.4);border-radius:9px;
  color:var(--text);font-family:var(--mono);font-size:12px;white-space:pre-wrap;
  word-break:break-word;max-height:160px;overflow-y:auto;}
.dtk-ui-editor-foot{display:flex;align-items:center;justify-content:space-between;gap:12px;
  padding:12px 16px;border-top:1px solid var(--border);background:var(--surface-2);
  flex:0 0 auto;flex-wrap:wrap;}
.dtk-ui-editor-foot-left{display:flex;align-items:center;gap:10px;flex-wrap:wrap;min-width:0;}
.dtk-ui-editor-foot-right{display:flex;align-items:center;gap:10px;flex:0 0 auto;margin-left:auto;}
.dtk-ui-editor-confirm{display:flex;align-items:center;gap:10px;flex-wrap:wrap;}
.dtk-ui-editor-confirm-text{font-size:12px;color:var(--text);max-width:460px;}
.dtk-ui-editor-confirm-text b{color:var(--st-anomaly-text);}
.dtk-ui-editor-confirm-text code{font-family:var(--mono);font-size:11px;background:var(--surface);
  border:1px solid var(--border);border-radius:4px;padding:1px 5px;}

/* --- drawers (run panel + jobs) --------------------------------------------- */
.dtk-ui-drawer-backdrop{position:fixed;inset:0;background:var(--scrim);z-index:40;display:none;}
.dtk-ui-drawer-backdrop.open{display:block;}
.dtk-ui-drawer{position:fixed;top:0;right:0;bottom:0;width:min(440px,100vw);background:var(--surface);
  border-left:1px solid var(--border);z-index:41;display:none;flex-direction:column;
  box-shadow:-20px 0 50px -20px var(--shadow);}
.dtk-ui-drawer.open{display:flex;}
.dtk-ui-drawer-head{display:flex;align-items:center;justify-content:space-between;gap:10px;
  padding:13px 16px;border-bottom:1px solid var(--border);flex:0 0 auto;}
.dtk-ui-drawer-title{font-family:var(--mono);font-size:13px;color:var(--text-strong);
  font-weight:700;text-transform:uppercase;letter-spacing:0.04em;}
.dtk-ui-drawer-close{border:1px solid var(--border);background:transparent;color:var(--muted);
  border-radius:7px;width:28px;height:28px;cursor:pointer;font-size:13px;}
.dtk-ui-drawer-close:hover{border-color:var(--st-anomaly);color:var(--st-anomaly-text);}
.dtk-ui-drawer-body{flex:1;min-height:0;overflow-y:auto;padding:14px 16px;display:flex;
  flex-direction:column;gap:14px;}

.dtk-ui-field{display:flex;flex-direction:column;gap:5px;}
.dtk-ui-field-label{font-family:var(--mono);font-size:10.5px;color:var(--faint);
  text-transform:uppercase;letter-spacing:0.05em;}
.dtk-ui-input,.dtk-ui-select{background:var(--bg);color:var(--text);border:1px solid var(--border);
  border-radius:7px;padding:8px 10px;font-family:var(--mono);font-size:12.5px;width:100%;}
.dtk-ui-input:focus,.dtk-ui-select:focus{outline:none;border-color:var(--clay);}
.dtk-ui-input::placeholder{color:var(--faint);}
.dtk-ui-row2{display:grid;grid-template-columns:1fr 1fr;gap:10px;}
.dtk-ui-checks{display:flex;gap:14px;flex-wrap:wrap;}
.dtk-ui-check{display:flex;align-items:center;gap:6px;font-size:12px;color:var(--muted);
  cursor:pointer;}
.dtk-ui-check input{accent-color:var(--clay);cursor:pointer;}
.dtk-ui-btnrow{display:flex;gap:8px;flex-wrap:wrap;}
.dtk-ui-btn{border:1px solid var(--border);background:var(--surface-2);color:var(--text);
  font-family:var(--sans);font-size:13px;font-weight:600;padding:9px 15px;border-radius:8px;
  cursor:pointer;flex:1 1 auto;}
.dtk-ui-btn:hover{border-color:var(--clay);}
.dtk-ui-btn:disabled{opacity:0.45;cursor:default;}
.dtk-ui-btn.primary{background:var(--clay);border-color:var(--clay);color:#fff;}
.dtk-ui-btn.primary:hover{background:var(--clay-700);}
.dtk-ui-btn.danger{background:transparent;border-color:var(--st-anomaly);color:var(--st-anomaly-text);}
.dtk-ui-btn.danger:hover{background:rgba(214,50,50,0.12);}
.dtk-ui-reason{font-size:11.5px;color:var(--st-nodata-text);}
.dtk-ui-log{background:var(--term-bg);border:1px solid var(--term-border);border-radius:9px;
  padding:10px 12px;font-family:var(--mono);font-size:12px;line-height:1.5;color:var(--term-text);
  max-height:320px;overflow-y:auto;white-space:pre-wrap;word-break:break-word;}
.dtk-ui-log-empty{color:var(--faint);font-style:italic;}
.dtk-ui-log-line.exit-ok{color:var(--st-recovery-text);font-weight:700;}
.dtk-ui-log-line.exit-fail{color:var(--st-anomaly-text);font-weight:700;}
.dtk-ui-log-line.exit-stop{color:var(--st-nodata-text);font-weight:700;}

/* --- jobs drawer ------------------------------------------------------------ */
.dtk-ui-joblist{display:flex;flex-direction:column;gap:7px;}
.dtk-ui-jobrow{display:flex;flex-direction:column;gap:4px;background:var(--surface-2);
  border:1px solid var(--border);border-radius:8px;padding:9px 11px;cursor:pointer;}
.dtk-ui-jobrow:hover{border-color:var(--clay);}
.dtk-ui-jobrow.active{border-color:var(--clay);box-shadow:inset 0 0 0 1px var(--clay);}
.dtk-ui-jobrow-top{display:flex;align-items:center;justify-content:space-between;gap:8px;}
.dtk-ui-jobrow-status{display:inline-flex;align-items:center;gap:6px;font-family:var(--mono);
  font-size:10.5px;text-transform:uppercase;letter-spacing:0.04em;}
.dtk-ui-jobrow-dot{width:7px;height:7px;border-radius:50%;flex:0 0 auto;}
.dtk-ui-jobrow-dot.pulse{animation:dtk-ui-pulse 1.2s ease-in-out infinite;}
.dtk-ui-jobrow-label{font-family:var(--mono);font-size:12px;color:var(--text);word-break:break-word;}
.dtk-ui-jobrow-meta{font-family:var(--mono);font-size:10.5px;color:var(--faint);}
.dtk-ui-jobrow-actions{display:flex;gap:6px;margin-top:2px;}
.dtk-ui-joblink{font-family:var(--mono);font-size:11px;color:var(--clay);}

/* --- toasts ------------------------------------------------------------------ */
.dtk-toasts{position:fixed;right:18px;bottom:18px;z-index:60;display:flex;flex-direction:column;
  gap:8px;max-width:360px;}
.dtk-toast{background:var(--surface);border:1px solid var(--border);border-radius:9px;
  padding:11px 14px;font-family:var(--sans);font-size:13px;color:var(--text);
  box-shadow:0 12px 30px -12px var(--shadow);animation:dtk-ui-toast-in 0.18s ease-out;}
.dtk-toast-error{border-color:var(--st-anomaly);}
.dtk-toast-info{border-color:var(--clay);}
.dtk-toast-out{opacity:0;transform:translateY(6px);transition:opacity 0.2s,transform 0.2s;}
@keyframes dtk-ui-toast-in{from{opacity:0;transform:translateY(6px);}to{opacity:1;transform:none;}}

/* --- editor tabs (Builder | YAML) -------------------------------------------
   Sits in the metric editor's .dtk-ui-editor-head, next to the title. */
.dtk-ui-edtabs{display:flex;gap:4px;}
.dtk-ui-edtab{border:1px solid var(--border);background:var(--surface);color:var(--faint);
  font-family:var(--mono);font-size:11.5px;padding:5px 12px;border-radius:7px;cursor:pointer;}
.dtk-ui-edtab:hover{color:var(--text);}
.dtk-ui-edtab.on{background:var(--clay);color:#fff;border-color:var(--clay);font-weight:600;}
.dtk-ui-edtab:disabled{opacity:0.4;cursor:not-allowed;}

/* --- live validation chip (editor footer) ------------------------------------ */
.dtk-ui-validchip{display:inline-flex;align-items:center;gap:6px;font-family:var(--mono);
  font-size:11px;color:var(--faint);cursor:help;}
.dtk-ui-validchip-dot{width:7px;height:7px;border-radius:50%;background:var(--faint);flex:0 0 auto;}
.dtk-ui-validchip.checking .dtk-ui-validchip-dot{animation:dtk-ui-pulse 1.2s ease-in-out infinite;}
.dtk-ui-validchip.ok{color:var(--st-recovery-text);}
.dtk-ui-validchip.ok .dtk-ui-validchip-dot{background:var(--st-recovery);}
.dtk-ui-validchip.warn{color:var(--st-nodata-text);}
.dtk-ui-validchip.warn .dtk-ui-validchip-dot{background:var(--st-nodata);}
.dtk-ui-validchip.err{color:var(--st-anomaly-text);}
.dtk-ui-validchip.err .dtk-ui-validchip-dot{background:var(--st-anomaly);}

/* --- next-steps strip (after a create save) --------------------------------- */
.dtk-ui-nextsteps{display:flex;align-items:center;justify-content:space-between;gap:12px;
  flex-wrap:wrap;background:rgba(46,158,115,0.1);border:1px solid rgba(46,158,115,0.35);
  border-radius:10px;padding:11px 14px;}
.dtk-ui-nextsteps.failed{background:rgba(214,50,50,0.08);border-color:rgba(214,50,50,0.35);}
.dtk-ui-nextsteps-text{font-size:13px;color:var(--text);}
.dtk-ui-nextsteps-text b{color:var(--text-strong);}
.dtk-ui-nextsteps-actions{display:flex;align-items:center;gap:8px;flex-wrap:wrap;}
.dtk-ui-nextsteps-close{border:0;background:transparent;color:var(--faint);cursor:pointer;
  font-size:14px;padding:2px 6px;line-height:1;}
.dtk-ui-nextsteps-close:hover{color:var(--text);}
.dtk-ui-nextsteps-link{color:var(--clay);text-decoration:underline;cursor:pointer;}
.dtk-ui-nextsteps-spin{width:7px;height:7px;border-radius:50%;background:var(--clay);
  animation:dtk-ui-pulse 1.2s ease-in-out infinite;flex:0 0 auto;}
/* an empty strip host must not eat a flex-gap slot in the root column */
.dtk-ui-nextsteps-box:empty{display:none;}

/* --- metric builder form: grid + rail ---------------------------------------
   Two columns: a scrollable parameter rail (~380px) + the query pane filling
   the rest. The shell gives .dtk-ui-form a flex-fill container (it lives
   inside .dtk-ui-editor-body in Builder mode), so it grows to fill the modal. */
.dtk-ui-form{display:grid;grid-template-columns:minmax(300px,380px) 1fr;gap:16px;
  flex:1;min-height:0;}
.dtk-ui-form-rail{overflow-y:auto;display:flex;flex-direction:column;gap:12px;
  padding-right:4px;min-height:0;}
.dtk-ui-form-main{display:flex;flex-direction:column;min-height:0;gap:10px;}
.dtk-ui-form-query{flex:1;min-height:0;display:flex;flex-direction:column;gap:10px;}

/* --- form sections ------------------------------------------------------------ */
.dtk-ui-form-sec{background:var(--surface-2);border:1px solid var(--border);border-radius:10px;
  padding:12px 13px;display:flex;flex-direction:column;gap:10px;flex:0 0 auto;}
.dtk-ui-form-sec-head{display:flex;align-items:center;justify-content:space-between;}
.dtk-ui-form-sec-title{font-family:var(--sans);font-size:12.5px;font-weight:700;
  color:var(--text-strong);text-transform:uppercase;letter-spacing:0.03em;}
.dtk-ui-form-sec-body{display:flex;flex-direction:column;gap:10px;}

/* --- collapsible "advanced" chunks (native <details>/<summary>) -------------- */
.dtk-ui-form-adv{border-top:1px dashed var(--border);padding-top:8px;margin-top:2px;}
.dtk-ui-form-adv-summary{cursor:pointer;font-family:var(--mono);font-size:11px;color:var(--faint);
  text-transform:uppercase;letter-spacing:0.04em;user-select:none;}
.dtk-ui-form-adv-summary:hover{color:var(--text);}
.dtk-ui-form-adv[open] > .dtk-ui-form-adv-summary{color:var(--clay);}
.dtk-ui-form-adv-body{display:flex;flex-direction:column;gap:10px;margin-top:8px;}

/* --- inline validation / warnings / status text ------------------------------ */
.dtk-ui-form-err-inline{font-size:11px;color:var(--st-anomaly-text);min-height:14px;}
.dtk-ui-form-err{font-size:12px;color:var(--st-anomaly-text);}
.dtk-ui-form-err:empty{display:none;}
.dtk-ui-form-warn{display:flex;flex-direction:column;gap:3px;font-size:11.5px;color:var(--st-nodata-text);}
.dtk-ui-form-warn:empty{display:none;}
.dtk-ui-form-hint-status{font-size:11px;color:var(--faint);font-style:italic;}
.dtk-ui-form-hint-status:empty{display:none;}

/* --- textareas (description / instructions / OSI paste) ---------------------- */
.dtk-ui-textarea{resize:vertical;min-height:56px;line-height:1.45;}

/* --- chip inputs (tags / mentions / synonyms / examples / custom channels) --- */
.dtk-ui-chipinput{display:flex;flex-direction:column;gap:6px;}
.dtk-ui-chipinput-chips{display:flex;flex-wrap:wrap;gap:5px;}
.dtk-ui-chipinput-chips:empty{display:none;}
.dtk-ui-chip{display:inline-flex;align-items:center;gap:4px;background:var(--surface-2);
  border:1px solid var(--border);border-radius:999px;padding:3px 5px 3px 10px;
  font-size:11.5px;color:var(--text);font-family:var(--mono);}
.dtk-ui-chip-x{border:0;background:transparent;color:var(--faint);cursor:pointer;
  font-size:11px;line-height:1;padding:2px 5px;border-radius:50%;}
.dtk-ui-chip-x:hover{color:var(--st-anomaly-text);background:rgba(214,50,50,0.12);}
.dtk-ui-chipinput-field{background:var(--bg);color:var(--text);border:1px solid var(--border);
  border-radius:7px;padding:6px 9px;font-family:var(--mono);font-size:12px;width:100%;}
.dtk-ui-chipinput-field:focus{outline:none;border-color:var(--clay);}
.dtk-ui-chipinput-field::placeholder{color:var(--faint);}

/* --- preserved-field chips (passthrough, read-only) -------------------------- */
.dtk-ui-preschips{display:flex;flex-wrap:wrap;gap:5px;}
.dtk-ui-preschip{display:inline-block;background:var(--surface-2);border:1px dashed var(--border);
  border-radius:999px;padding:3px 10px;font-size:11px;color:var(--faint);font-family:var(--mono);}

/* --- interval preset chips ----------------------------------------------------- */
.dtk-ui-chip-presets{display:flex;gap:6px;margin-top:4px;}
.dtk-ui-chip-preset{border:1px solid var(--border);background:var(--surface-2);color:var(--muted);
  font-family:var(--mono);font-size:11px;padding:3px 9px;border-radius:6px;cursor:pointer;}
.dtk-ui-chip-preset:hover{border-color:var(--clay);color:var(--text);}

/* --- detector rows ------------------------------------------------------------- */
.dtk-ui-detrows{display:flex;flex-direction:column;gap:8px;}
.dtk-ui-detrow{background:var(--surface);border:1px solid var(--border);border-radius:9px;
  padding:10px 11px;display:flex;flex-direction:column;gap:8px;}
.dtk-ui-detrow-head{display:flex;align-items:center;justify-content:space-between;gap:8px;}
.dtk-ui-detrow-head .dtk-ui-select{flex:1;}
.dtk-ui-detrow-readonly{font-size:11.5px;color:var(--faint);font-style:italic;flex:1;}
.dtk-ui-detrow-fields{display:flex;flex-wrap:wrap;gap:8px;}
.dtk-ui-detrow-fields .dtk-ui-field{flex:1 1 100px;min-width:90px;}
.dtk-ui-detrow-remove{border:1px solid var(--border);background:transparent;color:var(--muted);
  border-radius:6px;width:24px;height:24px;flex:0 0 auto;cursor:pointer;font-size:11px;
  line-height:1;}
.dtk-ui-detrow-remove:hover{border-color:var(--st-anomaly);color:var(--st-anomaly-text);}

/* --- label:url pair rows (alerting links) ------------------------------------- */
.dtk-ui-pairs{display:flex;flex-direction:column;gap:6px;align-items:flex-start;}
.dtk-ui-pairrow{display:flex;gap:6px;align-items:center;width:100%;}
.dtk-ui-pairrow .dtk-ui-input{flex:1 1 auto;min-width:0;}
.dtk-ui-pairkey{flex:0 0 34%;}

/* --- alerting rail fields + channel checkbox type suffix ---------------------- */
.dtk-ui-alerting-fields{display:flex;flex-direction:column;gap:10px;}
.dtk-ui-check-type{color:var(--faint);font-family:var(--mono);font-size:10.5px;}

/* --- sub-tabs (query pane: SQL | From OSI) ------------------------------------- */
.dtk-ui-subtabs{display:flex;gap:4px;border-bottom:1px solid var(--border);padding-bottom:8px;
  flex:0 0 auto;}
.dtk-ui-subtab{border:1px solid transparent;background:transparent;color:var(--faint);
  font-family:var(--sans);font-size:12.5px;font-weight:600;padding:6px 12px;border-radius:7px;
  cursor:pointer;}
.dtk-ui-subtab:hover{color:var(--text);}
.dtk-ui-subtab.on{background:var(--clay);color:#fff;}
.dtk-ui-subtab-panes{flex:1;min-height:0;display:flex;flex-direction:column;}
.dtk-ui-subtab-pane{flex:1;min-height:0;display:flex;flex-direction:column;gap:10px;
  overflow-y:auto;padding-top:10px;}

/* --- SQL editor (sql-editor.ts): a highlighted <pre> underneath a transparent
   <textarea>, perfectly overlapping — identical font/size/line-height/padding
   on both layers is what makes the illusion work. --------------------------- */
.dtk-ui-sqled{position:relative;flex:1;min-height:280px;border:1px solid var(--term-border);
  border-radius:9px;overflow:hidden;background:var(--term-bg);}
.dtk-ui-sqled-hl,.dtk-ui-sqled-ta{position:absolute;inset:0;margin:0;padding:12px 14px;
  font-family:var(--mono);font-size:12.5px;line-height:1.55;white-space:pre;tab-size:2;
  overflow:auto;border:0;}
.dtk-ui-sqled-hl{color:var(--term-text);pointer-events:none;}
.dtk-ui-sqled-hl code{white-space:pre;font-family:inherit;}
.dtk-ui-sqled-ta{background:transparent;color:transparent;caret-color:var(--term-text);
  resize:none;z-index:1;}
.dtk-ui-sqled-ta:focus{outline:none;}
.dtk-ui-sqled-ta:disabled{cursor:not-allowed;}
.dtk-ui-sqled-note{position:absolute;inset:0;z-index:2;display:flex;align-items:center;
  justify-content:center;text-align:center;padding:20px;background:rgba(33,30,26,0.9);
  color:var(--term-text);font-family:var(--sans);font-size:12.5px;line-height:1.5;}

/* SQL token colors — kw/str/cmt/jinja reuse existing brand tokens; num is the
   one new hardcoded shade the spec calls for (a muted syntax-highlight blue,
   not a brand color). */
.dtk-sql-kw{color:var(--clay);}
.dtk-sql-fn{color:var(--term-text);font-weight:700;}
.dtk-sql-str{color:var(--accent-green);}
.dtk-sql-num{color:#7ba5c9;}
.dtk-sql-cmt{color:var(--faint);font-style:italic;}
.dtk-sql-jinja{color:var(--st-nodata-text);}

/* --- responsive ------------------------------------------------------------- */
@media (max-width:980px){
  .dtk-ui-form{grid-template-columns:1fr;}
  .dtk-ui-form-rail{max-height:44vh;}
}
@media (max-width:860px){
  .dtk-ui-drawer{width:100vw;}
  .dtk-ui-row2{grid-template-columns:1fr;}
}
`;
  const style = document.createElement('style');
  style.setAttribute('data-dtk-ui', '');
  style.textContent = css;
  document.head.appendChild(style);
}
