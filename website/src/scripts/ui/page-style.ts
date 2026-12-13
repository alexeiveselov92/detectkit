// Styles for the RFC 0004 pages — the metric page, the incident page, the
// "Watched by" column — and the phone layout (bottom dock, card rows, 44px
// targets). Kept apart from style.ts so neither file grows past a screenful of
// concerns. Every colour is a tokens.css variable, like the rest of the page.

let injected = false;

export function injectPageStyle(): void {
  if (injected) return;
  injected = true;
  const css = `
/* --- shared ------------------------------------------------------------------ */
.dtk-back{border:0;background:transparent;color:var(--muted);font:inherit;font-size:13px;padding:2px 0;
  cursor:pointer;text-align:left;}
.dtk-back:hover{color:var(--clay-700);}
.dtk-ui-linkbtn{border:0;background:transparent;color:var(--clay-700);font:inherit;font-size:13px;
  padding:2px 0;cursor:pointer;}
.dtk-ui-linkbtn:hover{text-decoration:underline;}
.dtk-place-bar-page{align-items:flex-start;}
.dtk-ui .mono{font-family:var(--mono);}

/* --- the Overview: "Watched by" + the expanded row --------------------------- */
.dtk-ui-chevcell{padding-left:2px!important;padding-right:0!important;}
.dtk-ui-chev{border:0;background:transparent;color:var(--faint);font-size:12px;width:22px;height:22px;
  border-radius:5px;cursor:pointer;}
.dtk-ui-chev:hover{background:var(--surface-2);color:var(--text-strong);}
.dtk-ui-row.expanded{background:var(--surface-2);}
button.dtk-ui-name{border:0;background:transparent;font:inherit;font-weight:600;color:var(--text-strong);
  padding:0;cursor:pointer;text-align:left;overflow-wrap:anywhere;}
button.dtk-ui-name:hover{color:var(--clay-700);text-decoration:underline;}
.dtk-ui-watchcell{line-height:1.3;}
.dtk-ui-watchshort{display:block;font-family:var(--mono);font-size:12px;color:var(--text);
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
.dtk-ui-watchcell .dtk-ui-interval{font-size:11px;}
.dtk-ui-watchrow td{background:var(--surface-2);padding:6px 16px 14px 52px!important;}
.dtk-ui-watch{margin:0;display:grid;gap:8px;}
.dtk-ui-watchline{display:grid;grid-template-columns:150px 1fr;gap:12px;align-items:baseline;}
.dtk-ui-watchline dt{font-size:12px;color:var(--muted);font-weight:600;}
.dtk-ui-watchline dd{margin:0;font-size:13.5px;color:var(--text-strong);}
.dtk-ui-watchcfg{display:block;font-family:var(--mono);font-size:11.5px;color:var(--faint);margin-top:2px;}
.dtk-ui-watchlinks{display:flex;gap:16px;margin-top:10px;}

/* --- the metric page ------------------------------------------------------------ */
.dtk-mp-head{display:flex;flex-direction:column;gap:4px;min-width:0;}
.dtk-mp-titlerow{display:flex;align-items:center;gap:12px;flex-wrap:wrap;}
.dtk-mp-title{font-family:var(--mono);font-size:24px;font-weight:600;margin:0;color:var(--text-strong);
  overflow-wrap:anywhere;}
.dtk-mp-run{margin-left:4px;}
.dtk-mp-desc{margin:0;color:var(--muted);font-size:13.5px;max-width:760px;}
.dtk-mp-desc code{font-family:var(--mono);font-size:12.5px;color:var(--text-strong);}
.dtk-mp-tabs{display:flex;gap:4px;border-bottom:1px solid var(--border);overflow-x:auto;overflow-y:hidden;
  scrollbar-width:none;}
/* scrolls sideways on a phone, but never shows a bar: a classic (Windows) scrollbar
   would otherwise sit beside the tabs as a pair of arrows */
.dtk-mp-tabs::-webkit-scrollbar{display:none;}
.dtk-mp-tab{border:0;background:transparent;color:var(--muted);font:inherit;font-size:14px;
  padding:10px 14px;cursor:pointer;position:relative;white-space:nowrap;}
.dtk-mp-tab:hover{color:var(--text-strong);}
.dtk-mp-tab.on{color:var(--text-strong);font-weight:600;}
.dtk-mp-tab.on::after{content:'';position:absolute;left:10px;right:10px;bottom:0;height:2px;
  background:var(--clay);border-radius:2px;}
.dtk-mp-panel{display:flex;flex-direction:column;gap:16px;padding-top:16px;}
.dtk-mp-loading{padding:24px 0;}
.dtk-mp-reloading{position:relative;}
.dtk-mp-reloading>*{opacity:0.45;transition:opacity .15s;pointer-events:none;}
.dtk-mp-reloading::after{content:'Loading a wider range…';position:absolute;left:50%;top:40px;transform:translateX(-50%);
  padding:6px 12px;border-radius:6px;background:var(--surface);border:1px solid var(--border);color:var(--text);font-size:12px;}
.dtk-mp-tiles{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;}
.dtk-mp-tile{background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:12px 14px;
  min-width:0;}
.dtk-mp-tile.bad{border-color:var(--st-anomaly);}
.dtk-mp-tile-k{font-size:12px;color:var(--muted);}
.dtk-mp-tile-v{font-size:22px;font-weight:600;color:var(--text-strong);margin-top:2px;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
.dtk-mp-tile.bad .dtk-mp-tile-v{color:var(--st-anomaly-text);}
.dtk-mp-tile-s{font-size:12px;color:var(--faint);margin-top:2px;}
.dtk-mp-tile.small .dtk-mp-tile-v{font-size:15px;white-space:normal;line-height:1.35;padding-top:4px;}
.dtk-mp-chart{background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:12px;
  min-height:200px;}
.dtk-mp-chart .dtk-report .dtk-report-root{padding:0;max-width:none;margin:0;}
.dtk-mp-chart .dtk-report{background:transparent;}
.dtk-mp-note{border:1px dashed var(--clay);border-radius:8px;padding:10px 12px;margin:0 0 10px;font-size:13px;color:var(--text);background:var(--surface);}
.dtk-mp-cap{margin:8px 2px 0;font-size:12px;color:var(--faint);}
.dtk-mp-cards{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;}
.dtk-mp-card{background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:14px 16px;
  min-width:0;}
.dtk-mp-card p{margin:6px 0;}
.dtk-mp-h2{font-size:14px;font-weight:600;margin:0 0 10px;color:var(--text-strong);}
.dtk-mp-clean{border-color:var(--st-nodata);}
.dtk-mp-yaml{background:var(--term-bg);color:var(--term-text);border:1px solid var(--term-border);
  border-radius:8px;padding:12px 14px;font-family:var(--mono);font-size:12.5px;line-height:1.5;
  overflow:auto;max-height:70vh;margin:0;white-space:pre;}
.dtk-mp-htable{table-layout:auto;}
.dtk-mp-lastrun{margin:0;font-size:13.5px;}
.dtk-mp-history{display:flex;flex-direction:column;gap:12px;}
.dtk-mp-settings{min-height:200px;}
/* a viewer's Settings: the locked Builder (or the YAML), switched by two small buttons */
.dtk-mp-ro-bar{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin:4px 0 10px;}
.dtk-mp-ro-bar p{margin:0;}
.dtk-mp-ro-switch{display:inline-flex;border:1px solid var(--border);border-radius:8px;overflow:hidden;}
.dtk-mp-ro-btn{border:0;background:transparent;color:var(--muted);font:inherit;font-size:12.5px;
  padding:6px 14px;cursor:pointer;}
.dtk-mp-ro-btn.on{background:var(--surface-2);color:var(--text-strong);font-weight:600;}
.dtk-mp-ro .dtk-ui-form{height:auto;align-items:start;}
.dtk-mp-ro .dtk-ui-form-main{position:sticky;top:12px;}
.dtk-ui-form-ro .dtk-ui-chipinput-field{display:none;}
.dtk-mp-ro .dtk-ui-form-rail{overflow:visible;max-height:none;}
/* nothing to add, remove or compile when nothing can be saved */
.dtk-ui-form-ro button{display:none;}
.dtk-ui-form-ro summary{cursor:pointer;}
.dtk-ui-form-ro input:disabled,.dtk-ui-form-ro select:disabled,.dtk-ui-form-ro textarea:disabled{
  opacity:1;color:var(--text);cursor:default;}
.dtk-ui-overlay-modal.dtk-ui-editor-inline{max-width:none;height:auto;min-height:72vh;
  border:1px solid var(--border);border-radius:10px;box-shadow:none;}

/* --- the incident page ----------------------------------------------------------- */
.dtk-ip{max-width:1040px;display:flex;flex-direction:column;gap:18px;}
.dtk-ip-head{display:flex;flex-direction:column;gap:8px;}
.dtk-ip-titlerow{display:flex;align-items:center;gap:12px;flex-wrap:wrap;}
.dtk-ip-title{font-size:26px;font-weight:600;margin:0;color:var(--text-strong);}
.dtk-ip-summary{margin:0;font-size:15px;color:var(--text);max-width:820px;}
.dtk-ip-facts{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:6px 0 0;}
.dtk-ip-facts div{border-top:1px solid var(--border);padding-top:8px;}
.dtk-ip-facts dt{font-size:12px;color:var(--muted);}
.dtk-ip-facts dd{margin:2px 0 0;font-size:14px;color:var(--text-strong);}
.dtk-ip-sec{display:flex;flex-direction:column;gap:8px;}
.dtk-ip-h2{display:flex;align-items:center;gap:10px;font-size:17px;font-weight:600;margin:6px 0 0;
  color:var(--text-strong);}
.dtk-ip-lead{margin:0;color:var(--muted);font-size:13.5px;}
.dtk-ip-fig{margin:0;background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:14px;}
.dtk-dev-svg{width:100%;height:auto;display:block;font-family:var(--mono);}
.dtk-dev-span{fill:var(--st-anomaly);opacity:.08;}
.dtk-dev-grid{stroke:var(--border);stroke-width:1;}
.dtk-dev-zero{stroke:var(--muted);stroke-width:1.2;stroke-dasharray:5 4;}
.dtk-dev-tick{fill:var(--faint);font-size:11px;}
.dtk-dev-note{fill:var(--muted);font-size:11px;}
.dtk-dev-line{fill:none;stroke-width:2;stroke-linejoin:round;stroke-linecap:round;}
.dtk-dev-end{font-size:11.5px;font-weight:600;}
.dtk-dev-alert{fill:var(--st-anomaly);}
.dtk-ip-nochart{padding:28px 8px;}
.dtk-ip-legend{list-style:none;margin:12px 0 0;padding:0;display:flex;flex-wrap:wrap;gap:8px 20px;}
.dtk-ip-legend li{display:flex;align-items:center;gap:8px;font-size:13px;}
.dtk-ip-swatch{display:inline-block;width:14px;height:3px;border-radius:2px;}
.dtk-ip-why{margin:12px 0 0;font-size:13.5px;color:var(--text);}
.dtk-ip-log{list-style:none;margin:0;padding:6px 16px;background:var(--surface);border:1px solid var(--border);
  border-radius:10px;}
.dtk-ip-log li{display:grid;grid-template-columns:96px 14px 1fr;gap:10px;align-items:baseline;padding:10px 0;
  border-bottom:1px solid var(--border);}
.dtk-ip-log li:last-child{border-bottom:0;}
.dtk-ip-at{font-size:12px;color:var(--muted);}
.dtk-ip-dot{width:9px;height:9px;border-radius:50%;display:inline-block;transform:translateY(1px);}
.dtk-ip-what{color:var(--text-strong);}
.dtk-ip-near{border:1px dashed var(--border-strong);border-radius:10px;padding:12px 14px;display:flex;
  flex-direction:column;gap:4px;}
.dtk-ip-open{align-self:flex-start;border:0;background:transparent;color:var(--clay-700);font:inherit;
  font-size:13px;padding:2px 0;cursor:pointer;}
.dtk-ip-open:hover{text-decoration:underline;}

/* --- the place dock icons (hidden on wide screens) -------------------------------- */
.dtk-ui-nav-icon{display:none;}
.dtk-now{display:none;}

@media (max-width:980px){
  .dtk-mp-tiles{grid-template-columns:repeat(2,minmax(0,1fr));}
  .dtk-mp-cards{grid-template-columns:1fr;}
  .dtk-ip-facts{grid-template-columns:repeat(2,minmax(0,1fr));}
}

/* --- the phone (RFC 0004): a bottom dock, card rows, 44px targets ------------------ */
@media (max-width:720px){
  .dtk-ui-root{padding:10px 12px calc(92px + env(safe-area-inset-bottom));gap:12px;}
  .dtk-ui-header{padding-top:max(10px,env(safe-area-inset-top));padding-bottom:10px;margin:-10px 0 -12px;}
  .dtk-mp-chart{padding:8px;}
  .dtk-ui-tags{flex-wrap:nowrap;overflow-x:auto;scrollbar-width:none;-webkit-overflow-scrolling:touch;}
  .dtk-ui-tags .dtk-ui-tag{flex:0 0 auto;min-height:44px;}
  .dtk-mp-chart .dtk-report .dtk-chart{height:280px;}
  .dtk-mp-chart .dtk-report .dtk-alert-row{flex-wrap:wrap;}
  .dtk-mp-chart .dtk-report .dtk-alert-body{flex-basis:100%;}
  .dtk-ui-header .dtk-ui-runbtn,.dtk-ui-header .dtk-ui-newbtn,.dtk-ui-header .dtk-ui-jobschip,
  .dtk-ui-header .dtk-ui-progresschip{display:none!important;}
  .dtk-ui-header .dtk-theme-toggle,.dtk-ui-header .dtk-ui-iconbtn{min-width:44px;min-height:44px;}
  .dtk-ui-nav{position:fixed;left:0;right:0;bottom:0;z-index:40;margin:0;display:grid;
    grid-template-columns:repeat(var(--dock-n,4),1fr);gap:0;background:var(--surface);
    border-top:1px solid var(--border);padding:6px 6px calc(22px + env(safe-area-inset-bottom));
    box-shadow:0 -4px 16px var(--shadow);overflow:visible;order:0;flex-basis:auto;}
  .dtk-ui-nav-btn{display:flex;flex-direction:column;align-items:center;gap:3px;min-height:48px;
    padding:6px 2px;font-size:11.5px;border-radius:10px;}
  .dtk-ui-nav-btn.on{color:var(--clay-700);background:var(--surface-2);}
  .dtk-ui-nav-btn.on::after{display:none;}
  .dtk-ui-nav-icon{display:block;width:22px;height:22px;}
  .dtk-now{display:flex;flex-direction:column;gap:10px;background:var(--surface);border:1px solid var(--border);
    border-radius:12px;padding:14px;}
  .dtk-now.alerting{border-color:var(--st-anomaly);}
  .dtk-now-k{font-size:12px;color:var(--muted);}
  .dtk-now-v{font-size:19px;font-weight:600;color:var(--text-strong);}
  .dtk-now button{min-height:44px;}
  .dtk-place-bar{flex-direction:column;align-items:stretch;}
  .dtk-ui-tags{flex-wrap:nowrap;overflow-x:auto;-webkit-overflow-scrolling:touch;}
  /* the metrics table reads as rows of cards: dot, name, trend, status */
  .dtk-ui-table:not(.dtk-inc-table):not(.dtk-mp-htable) col{width:auto!important;}
  .dtk-ui-table:not(.dtk-inc-table):not(.dtk-mp-htable) thead{display:none;}
  .dtk-ui-row td:nth-child(1),.dtk-ui-row td:nth-child(4),.dtk-ui-row td:nth-child(6),
  .dtk-ui-row td:nth-child(7),.dtk-ui-row td:nth-child(8),.dtk-ui-row td:nth-child(10),
  .dtk-ui-row td:nth-child(11){display:none;}
  .dtk-ui-row td{min-height:44px;}
  .dtk-ui-row td:nth-child(5){width:96px;}
  .dtk-ui-row .dtk-spark{width:88px!important;}
  .dtk-ui-watchrow td{padding:8px 10px 12px!important;}
  .dtk-ui-watchline{grid-template-columns:1fr;gap:2px;}
  .dtk-inc-table{display:block;overflow-x:auto;}
  .dtk-mp-tiles{grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;}
  .dtk-mp-tile-v{font-size:18px;}
  .dtk-mp-tab{padding:12px 12px;min-height:44px;}
  .dtk-mp-title{font-size:19px;}
  .dtk-ip-title{font-size:21px;}
  .dtk-ip-log li{grid-template-columns:78px 12px 1fr;}
  .dtk-ip-facts{grid-template-columns:repeat(2,minmax(0,1fr));}
  .dtk-ui-overlay-modal.dtk-ui-editor-inline{min-height:60vh;}
}
`;
  const style = document.createElement('style');
  style.setAttribute('data-dtk-ui-pages', '');
  style.textContent = css;
  document.head.appendChild(style);
}
