/**
 * SiteEval MVP — Оценка участка
 * Шаг 1: Загрузка ЗУ (ПКК или координаты МСК) + автозона инсоляции СанПиН
 * Шаг 2: Нарезка УДС (свободное черчение + перебор BSP-нарезки кварталов)
 * Шаг 3: Расчёт застройки (3 варианта STREET_FRONT), инсоляция 3D, ТЭП и экспорт
 */
(function () {
  'use strict';

  // --- APPLICATION STATE ---
  const state = {
    currentStep: 1,

    // Step 1
    mode: 'cadastre', // 'cadastre' | 'points'
    cad_query: '',
    gpzu_coordinates: '',
    override_lat: 0.0,
    override_lon: 0.0,
    userHasMovedSite: false,
    isLocked: false,

    // Step 2
    road_preset: 'custom',
    uds_mode: 'custom',
    road_width: 8.0,
    road_setback: 3.0,
    road_fillet: 8.0,
    min_block_area: 15000,
    block_seed: 0,
    custom_roads: [],
    frozen_auto_roads: [],
    isDrawingRoad: false,
    drawingRoadPoints: [],
    activeHandleDrag: null,

    // Generation & Step 3
    max_building_height_m: 45,
    building_gap: 18,
    max_sections: 8,
    max_bcr: 40,
    surrounding_height_overrides: {},
    isProjectInsolActive: false,
    isSurrInsolActive: false,

    currentScenario: null,
    currentScenarios: [],
    activeVariantIndex: 0,

    // Canvas & Layers
    layerVisibility: { road: true, fire: false },
    activeView: 'svg', // 'svg' | '3d'
    activeBasemap: 'osm',
    basemapOpacity: 0.8,
    currentData: null,
    isBusy: false,
    isGenerating: false
  };

  // --- FORMATTERS ---
  const nf = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 1 });
  const nf2 = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 });
  const nfInt = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 0 });

  function fmtNum(val) { return (val === undefined || val === null || isNaN(val)) ? '—' : nf.format(val); }
  function fmtNum2(val) { return (val === undefined || val === null || isNaN(val)) ? '—' : nf2.format(val); }
  function fmtInt(val) { return (val === undefined || val === null || isNaN(val)) ? '—' : nfInt.format(val); }
  function round1(v) { return Math.round(v * 10) / 10; }

  function escapeHtml(str) {
    if (str == null) return '';
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  // --- DOM REFERENCES ---
  const el = {
    hdrParcelBadge: document.getElementById('hdr-parcel-badge'),
    stepperStep1: document.getElementById('stepper-step-1'),
    stepperStep2: document.getElementById('stepper-step-2'),
    stepperStep3: document.getElementById('stepper-step-3'),

    panelHeroArea: document.getElementById('panel-hero-area'),
    panelHeroBlocks: document.getElementById('panel-hero-blocks'),
    panelStep1Content: document.getElementById('panel-step-1-content'),
    panelStep2Content: document.getElementById('panel-step-2-content'),
    panelStep3Content: document.getElementById('panel-step-3-content'),

    rightPanelStep1: document.getElementById('right-panel-step-1'),
    rightPanelStep2: document.getElementById('right-panel-step-2'),
    rightPanelStep3: document.getElementById('right-panel-step-3'),

    // Step 1
    modeBtns: document.querySelectorAll('.mode-btn'),
    panes: {
      cadastre: document.getElementById('pane-mode-cadastre'),
      points: document.getElementById('pane-mode-points')
    },
    inputCadNum: document.getElementById('input-cad-num'),
    btnFetchPkk: document.getElementById('btn-fetch-pkk'),
    pkkBadge: document.getElementById('pkk-badge'),
    textareaCoords: document.getElementById('textarea-coords'),
    btnApplyCoords: document.getElementById('btn-apply-coords'),
    digitizeStatusBadge: document.getElementById('digitize-status-badge'),
    step1ErrorBox: document.getElementById('step1-error-box'),
    step1InsolationZoneLabel: document.getElementById('step1-insolation-zone-label'),
    btnLockSite: document.getElementById('btn-lock-site'),

    // Step 1 Right Panel
    verificationCard: document.getElementById('verification-card'),
    verifTitle: document.getElementById('verif-title'),
    verifDesc: document.getElementById('verif-desc'),
    pCad: document.getElementById('p-cad'),
    pAreaHa: document.getElementById('p-area-ha'),
    pAreaSqm: document.getElementById('p-area-sqm'),
    pRegion: document.getElementById('p-region'),
    pAddress: document.getElementById('p-address'),
    pDimensions: document.getElementById('p-dimensions'),
    pBuildableArea: document.getElementById('p-buildable-area'),
    pInsolationZone: document.getElementById('p-insolation-zone'),

    // Step 2
    sliderRoadWidth: document.getElementById('slider-road-width'),
    valRoadWidth: document.getElementById('val-road-width'),
    inputMinBlockArea: document.getElementById('input-min-block-area'),
    valBlockSeed: document.getElementById('val-block-seed'),
    btnBspNext: document.getElementById('btn-bsp-next'),
    btnBspReset: document.getElementById('btn-bsp-reset'),
    valCustomCount: document.getElementById('val-custom-count'),
    btnDrawRoad: document.getElementById('btn-draw-road'),
    btnDrawIcon: document.getElementById('btn-draw-icon'),
    btnDrawText: document.getElementById('btn-draw-text'),
    btnFinishCurrentRoad: document.getElementById('btn-finish-current-road'),
    btnClearRoads: document.getElementById('btn-clear-roads'),
    customRoadsList: document.getElementById('custom-roads-list'),
    btnStep2Back: document.getElementById('btn-step2-back'),

    // Step 2 Right Panel
    verifBlocksCount: document.getElementById('verif-blocks-count'),
    tbSiteArea: document.getElementById('tb-site-area'),
    tbRoadsArea: document.getElementById('tb-roads-area'),
    tbRoadsShare: document.getElementById('tb-roads-share'),
    tbBufferArea: document.getElementById('tb-buffer-area'),
    tbBlocksArea: document.getElementById('tb-blocks-area'),
    tbBlocksShare: document.getElementById('tb-blocks-share'),
    tbRoadsLength: document.getElementById('tb-roads-length'),
    tbBlocksCount: document.getElementById('tb-blocks-count'),
    tbBlocksBadge: document.getElementById('tb-blocks-badge'),
    tbodySubBlocks: document.getElementById('tbody-sub-blocks'),

    // Generation & Step 3
    sliderStep3Height: document.getElementById('slider-step3-height'),
    valStep3Height: document.getElementById('val-step3-height'),
    inputBuildingGap: document.getElementById('input-building-gap'),
    sliderStep3MaxSections: document.getElementById('slider-step3-max-sections'),
    labelStep3MaxSections: document.getElementById('label-step3-max-sections'),
    sliderStep3Bcr: document.getElementById('slider-step3-bcr'),
    valStep3Bcr: document.getElementById('val-step3-bcr'),
    btnGenerateLayout: document.getElementById('btn-generate-layout'),
    btnRecalcStep3: document.getElementById('btn-recalc-step3'),
    btnToggleProjInsol: document.getElementById('btn-toggle-proj-insol'),
    btnToggleSurrInsol: document.getElementById('btn-toggle-surr-insol'),
    btnExport3d: document.getElementById('btn-export-3d'),
    btnExportReport: document.getElementById('btn-export-report'),
    btnExportReportHtml: document.getElementById('btn-export-report-html'),
    btnStep3Back: document.getElementById('btn-step3-back'),

    // Section Library Modal
    btnHeaderSections: document.getElementById('btn-header-sections'),
    modalSectionsTable: document.getElementById('modal-sections-table'),
    modalSectionsCount: document.getElementById('modal-sections-count'),
    tbodySectionsLibrary: document.getElementById('tbody-sections-library'),
    btnCloseSectionsModal: document.getElementById('btn-close-sections-modal'),
    btnCloseSectionsModalFooter: document.getElementById('btn-close-sections-modal-footer'),

    // Step 3 Right Panel
    verifTitleStep3: document.getElementById('verif-title-step3'),
    verifBuildingsCount: document.getElementById('verif-buildings-count'),
    verifSectionsCount: document.getElementById('verif-sections-count'),
    badgeInsolStatus: document.getElementById('badge-insol-status'),
    tepInsolPct: document.getElementById('tep-insol-pct'),
    tepInsolNorm: document.getElementById('tep-insol-norm'),
    tepInsolSurrImpact: document.getElementById('tep-insol-surr-impact'),
    tepInsolSurr: document.getElementById('tep-insol-surr'),
    surrOverridesCountText: document.getElementById('surr-overrides-count-text'),
    btnResetSurrOverrides: document.getElementById('btn-reset-surr-overrides'),
    tepGfa: document.getElementById('tep-gfa'),
    tepLiving: document.getElementById('tep-living'),
    tepComm: document.getElementById('tep-comm'),
    tepFootprint: document.getElementById('tep-footprint'),
    tepBcr: document.getElementById('tep-bcr'),
    tepFar: document.getElementById('tep-far'),
    tepPop: document.getElementById('tep-pop'),
    tepApts: document.getElementById('tep-apts'),
    tepBuildingsSections: document.getElementById('tep-buildings-sections'),
    tepAptStudio: document.getElementById('tep-apt-studio'),
    tepApt1k: document.getElementById('tep-apt-1k'),
    tepApt2k: document.getElementById('tep-apt-2k'),
    tepApt3k: document.getElementById('tep-apt-3k'),
    tepApt4k: document.getElementById('tep-apt-4k'),
    sectionInspectorTag: document.getElementById('section-inspector-tag'),
    sectionInspectorBody: document.getElementById('section-inspector-body'),
    valBuildingsCountBadge: document.getElementById('val-buildings-count-badge'),
    tbodyBuildingsExplication: document.getElementById('tbody-buildings-explication'),

    // Center Canvas
    tabCanvasSvg: document.getElementById('tab-canvas-svg'),
    tabCanvas3d: document.getElementById('tab-canvas-3d'),
    canvasPanes: {
      svg: document.getElementById('pane-svg'),
      view3d: document.getElementById('pane-3d')
    },
    canvasBasemapBar: document.getElementById('canvas-basemap-bar'),
    canvasLayersBar: document.getElementById('canvas-layers-bar'),
    basemapBtns: document.querySelectorAll('.basemap-pill-btn'),
    sliderBasemapOpacity: document.getElementById('slider-basemap-opacity'),
    labelBasemapOpacity: document.getElementById('label-basemap-opacity'),
    btnToggleRoad: document.getElementById('btn-toggle-road'),
    btnToggleFire: document.getElementById('btn-toggle-fire'),

    canvasEmptyState: document.getElementById('canvas-empty-state'),
    iframe3d: document.getElementById('iframe-3d'),
    dock3dScenarios: document.getElementById('dock-3d-scenarios'),
    dockScenarioButtons: document.getElementById('dock-scenario-buttons'),
    floatingRecalcWrap: document.getElementById('floating-recalc-wrap'),
    btnFloatingRecalc: document.getElementById('btn-floating-recalc'),
    canvasLoadingOverlay: document.getElementById('canvas-loading-overlay'),
    canvasLoadingText: document.getElementById('canvas-loading-text'),
    canvasLoadingSubtext: document.getElementById('canvas-loading-subtext'),
    calcProgressPctBadge: document.getElementById('calc-progress-pct-badge'),
    calcProgressBarFill: document.getElementById('calc-progress-bar-fill'),
    cadZoomControls: document.getElementById('cad-zoom-controls'),
    btnZoomIn: document.getElementById('btn-zoom-in'),
    btnZoomReset: document.getElementById('btn-zoom-reset'),
    btnZoomOut: document.getElementById('btn-zoom-out'),
    compassSvg: document.getElementById('compass-svg'),
    labelCoords: document.getElementById('label-coords'),
    labelDimensions: document.getElementById('label-dimensions'),

    // SVG Elements
    svgCanvas: document.getElementById('svg-canvas'),
    svgWorld: document.getElementById('svg-world'),
    svgBasemapLayer: document.getElementById('svg-basemap-layer'),
    svgSiteBoundLayer: document.getElementById('svg-site-bound-layer'),
    svgRoadCorridorLayer: document.getElementById('svg-road-corridor-layer'),
    svgRoadBufferLayer: document.getElementById('svg-road-buffer-layer'),
    svgRoadCenterlinesLayer: document.getElementById('svg-road-centerlines-layer'),
    svgSubBlocksLayer: document.getElementById('svg-sub-blocks-layer'),
    svgFireSafetyLayer: document.getElementById('svg-fire-safety-layer'),
    svgBuildingsLayer: document.getElementById('svg-buildings-layer'),
    svgSectionsLayer: document.getElementById('svg-sections-layer'),
    svgRoadHandlesLayer: document.getElementById('svg-road-handles-layer'),
    svgRoadDrawingLayer: document.getElementById('svg-road-drawing-layer'),
    svgBuildingPopover: document.getElementById('svg-building-popover')
  };

  // --- SVG PAN & ZOOM ---
  let svgScale = 1.0;
  let svgTx = 0;
  let svgTy = 0;
  let isPanningSvg = false;
  let panStartX = 0;
  let panStartY = 0;

  function applySvgTransform() {
    if (el.svgWorld) {
      el.svgWorld.setAttribute('transform', `matrix(${svgScale} 0 0 ${svgScale} ${svgTx} ${svgTy})`);
    }
  }

  function fitSvgToViewport(viewBoxStr) {
    if (!el.svgCanvas) return;
    const rect = el.svgCanvas.getBoundingClientRect();
    const cw = rect.width || 800;
    const ch = rect.height || 600;
    const parts = (viewBoxStr || '0 0 1000 700').split(/\s+/).map(Number);
    const vx = parts[0] || 0;
    const vy = parts[1] || 0;
    const vw = parts[2] || 1000;
    const vh = parts[3] || 700;
    svgScale = Math.min(cw / vw, ch / vh) * 0.90;
    svgTx = (cw - vw * svgScale) / 2 - vx * svgScale;
    svgTy = (ch - vh * svgScale) / 2 - vy * svgScale;
    applySvgTransform();
  }

  // --- COORDINATE TRANSFORM HELPERS ---
  function getSvgMeta(data) {
    if (!data) return null;
    const m = data.svg_meta || data.svg_transform;
    if (!m) return null;
    return {
      minx: m.minx !== undefined ? m.minx : (m.min_x || 0),
      miny: m.miny !== undefined ? m.miny : (m.min_y || 0),
      maxx: m.maxx !== undefined ? m.maxx : (m.max_x !== undefined ? m.max_x : 100),
      maxy: m.maxy !== undefined ? m.maxy : (m.max_y !== undefined ? m.max_y : 100),
      scale: m.scale || 1,
      ox: m.ox !== undefined ? m.ox : (m.pad || 50),
      oy: m.oy !== undefined ? m.oy : (m.pad || 50),
    };
  }

  function getCoordHelpers() {
    const m = getSvgMeta(state.currentData);
    if (!m) {
      return { svgToSite: (x, y) => [x, y], siteToSvg: (x, y) => [x, y] };
    }
    const { minx, maxy, scale: s, ox, oy } = m;

    return {
      svgToSite(sx, sy) {
        return [round1((sx - ox) / s + minx), round1(maxy - (sy - oy) / s)];
      },
      siteToSvg(x, y) {
        return [ox + (x - minx) * s, oy + (maxy - y) * s];
      }
    };
  }

  // --- SLIPPY-MAP BASEMAP FOR 2D SVG ---
  function localMetersToWgs84(x, y, centerLat, centerLon) {
    const latRad = centerLat * Math.PI / 180.0;
    const mPerDegLat = 111132.92 - 559.82 * Math.cos(2 * latRad) + 1.175 * Math.cos(4 * latRad);
    const mPerDegLon = 111412.84 * Math.cos(latRad) - 93.5 * Math.cos(3 * latRad);
    return { lat: centerLat + (y / mPerDegLat), lon: centerLon + (x / mPerDegLon) };
  }

  function wgs84ToLocalMeters(lon, lat, centerLat, centerLon) {
    const latRad = centerLat * Math.PI / 180.0;
    const mPerDegLat = 111132.92 - 559.82 * Math.cos(2 * latRad) + 1.175 * Math.cos(4 * latRad);
    const mPerDegLon = 111412.84 * Math.cos(latRad) - 93.5 * Math.cos(3 * latRad);
    return { x: (lon - centerLon) * mPerDegLon, y: (lat - centerLat) * mPerDegLat };
  }

  function lon2tile(lon, zoom) { return Math.floor(((lon + 180) / 360) * Math.pow(2, zoom)); }
  function lat2tile(lat, zoom) {
    const r = (lat * Math.PI) / 180;
    return Math.floor(((1 - Math.log(Math.tan(r) + 1 / Math.cos(r)) / Math.PI) / 2) * Math.pow(2, zoom));
  }
  function tile2lon(x, zoom) { return (x / Math.pow(2, zoom)) * 360 - 180; }
  function tile2lat(y, zoom) {
    const n = Math.PI - (2 * Math.PI * y) / Math.pow(2, zoom);
    return (180 / Math.PI) * Math.atan(0.5 * (Math.exp(n) - Math.exp(-n)));
  }

  function updateSvgBasemap() {
    if (!el.svgBasemapLayer) return;
    const data = state.currentData;
    const meta = getSvgMeta(data);
    if (state.activeBasemap === 'none' || !data || !data.geo_center || !meta) {
      el.svgBasemapLayer.innerHTML = '';
      return;
    }

    const { lat: cLat, lon: cLon } = data.geo_center;
    const { minx: min_x, miny: min_y, maxx: max_x, maxy: max_y } = meta;
    const { siteToSvg } = getCoordHelpers();
    const padM = Math.max(250, Math.max((max_x || 200) - (min_x || 0), (max_y || 200) - (min_y || 0)) * 0.75);
    const sw = localMetersToWgs84((min_x || 0) - padM, (min_y || 0) - padM, cLat, cLon);
    const ne = localMetersToWgs84((max_x || 200) + padM, (max_y || 200) + padM, cLat, cLon);

    let zoom = 17;
    let minTileX = lon2tile(sw.lon, zoom);
    let maxTileX = lon2tile(ne.lon, zoom);
    let minTileY = lat2tile(ne.lat, zoom);
    let maxTileY = lat2tile(sw.lat, zoom);

    while (zoom > 13 && (maxTileX - minTileX + 1) * (maxTileY - minTileY + 1) > 64) {
      zoom--;
      minTileX = lon2tile(sw.lon, zoom);
      maxTileX = lon2tile(ne.lon, zoom);
      minTileY = lat2tile(ne.lat, zoom);
      maxTileY = lat2tile(sw.lat, zoom);
    }

    let html = `<g opacity="${state.basemapOpacity}" style="pointer-events: none;">`;
    for (let tx = minTileX; tx <= maxTileX; tx++) {
      for (let ty = minTileY; ty <= maxTileY; ty++) {
        const tLonW = tile2lon(tx, zoom);
        const tLonE = tile2lon(tx + 1, zoom);
        const tLatN = tile2lat(ty, zoom);
        const tLatS = tile2lat(ty + 1, zoom);
        const mNW = wgs84ToLocalMeters(tLonW, tLatN, cLat, cLon);
        const mSE = wgs84ToLocalMeters(tLonE, tLatS, cLat, cLon);
        const [sxNW, syNW] = siteToSvg(mNW.x, mNW.y);
        const [sxSE, sySE] = siteToSvg(mSE.x, mSE.y);
        const w = Math.abs(sxSE - sxNW);
        const h = Math.abs(sySE - syNW);
        let url = `https://tile.openstreetmap.org/${zoom}/${tx}/${ty}.png`;
        if (state.activeBasemap === 'satellite') {
          url = `https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/${zoom}/${ty}/${tx}`;
        } else if (state.activeBasemap === 'light') {
          url = `https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/${zoom}/${ty}/${tx}`;
        }
        html += `<image href="${url}" x="${sxNW.toFixed(2)}" y="${syNW.toFixed(2)}" width="${(w + 0.6).toFixed(2)}" height="${(h + 0.6).toFixed(2)}" preserveAspectRatio="none" />`;
      }
    }
    html += '</g>';
    el.svgBasemapLayer.innerHTML = html;
  }

  // --- ERROR & EMPTY STATE ---
  function showStep1Error(msg) {
    if (el.step1ErrorBox) {
      el.step1ErrorBox.textContent = msg;
      el.step1ErrorBox.style.display = 'block';
    }
    if (el.verificationCard) {
      el.verificationCard.className = 'verification-card unverified';
    }
    if (el.verifTitle) el.verifTitle.textContent = 'Ошибка загрузки ЗУ';
    if (el.verifDesc) el.verifDesc.textContent = msg;
  }

  function clearStep1Error() {
    if (el.step1ErrorBox) {
      el.step1ErrorBox.textContent = '';
      el.step1ErrorBox.style.display = 'none';
    }
  }

  function initEmptyState() {
    if (el.canvasEmptyState) el.canvasEmptyState.style.display = 'flex';
    if (el.hdrParcelBadge) el.hdrParcelBadge.textContent = 'Ожидание ЗУ';
    if (el.panelHeroArea) el.panelHeroArea.textContent = '— га';
    if (el.step1InsolationZoneLabel) el.step1InsolationZoneLabel.textContent = 'Определяется после загрузки ЗУ';
    if (el.pInsolationZone) el.pInsolationZone.textContent = '—';
    if (el.btnLockSite) {
      el.btnLockSite.style.opacity = '0.45';
      el.btnLockSite.style.pointerEvents = 'none';
    }
    if (el.canvasLayersBar && state.currentStep === 1) el.canvasLayersBar.style.display = 'none';
  }

  function resetPipelineForNewSite() {
    state.custom_roads = [];
    state.frozen_auto_roads = [];
    state.block_seed = 0;
    state.isLocked = false;
    state.currentScenario = null;
    state.currentScenarios = [];
    state.activeVariantIndex = 0;
    state.surrounding_height_overrides = {};
    state.isProjectInsolActive = false;
    state.isSurrInsolActive = false;

    if (el.valBlockSeed) el.valBlockSeed.textContent = 'Вариант #0';
    updateCustomRoadsUI();
    updateSurroundingOverridesBadge();
    updateInsolationButtonUI();
    if (el.dock3dScenarios) el.dock3dScenarios.style.display = 'none';
    if (el.floatingRecalcWrap) el.floatingRecalcWrap.style.display = 'none';

    if (el.svgBuildingsLayer) el.svgBuildingsLayer.innerHTML = '';
    if (el.svgSectionsLayer) el.svgSectionsLayer.innerHTML = '';
    if (el.svgFireSafetyLayer) el.svgFireSafetyLayer.innerHTML = '';
    hideSvgBuildingPopover();

    if (el.verifTitleStep3) el.verifTitleStep3.textContent = 'Ожидание расчёта';
    if (el.verifBuildingsCount) el.verifBuildingsCount.textContent = '—';
    if (el.verifSectionsCount) el.verifSectionsCount.textContent = '—';
    if (el.valBuildingsCountBadge) el.valBuildingsCountBadge.textContent = '—';
    [el.tepGfa, el.tepLiving, el.tepComm, el.tepFootprint, el.tepBcr, el.tepFar, el.tepPop, el.tepApts, el.tepBuildingsSections,
      el.tepAptStudio, el.tepApt1k, el.tepApt2k, el.tepApt3k, el.tepApt4k].forEach(node => {
      if (node) node.textContent = '—';
    });
    if (el.tbodyBuildingsExplication) {
      el.tbodyBuildingsExplication.innerHTML = '<tr><td colspan="4" style="text-align: center; color: var(--text-muted); padding: 12px;">Застройка не рассчитана</td></tr>';
    }
    if (el.sectionInspectorTag) el.sectionInspectorTag.textContent = '—';
    if (el.sectionInspectorBody) {
      el.sectionInspectorBody.textContent = 'Кликните по секции на 2D плане или в 3D модели для просмотра характеристик.';
    }
    renderInsolationSummary(null, null);
  }

  // --- STEPPER ---
  function setStep(step) {
    if ((step === 2 || step === 3) && !state.currentData) return;
    state.currentStep = step;

    if (el.panelStep1Content) el.panelStep1Content.style.display = (step === 1) ? 'flex' : 'none';
    if (el.panelStep2Content) el.panelStep2Content.style.display = (step === 2) ? 'flex' : 'none';
    if (el.panelStep3Content) el.panelStep3Content.style.display = (step === 3) ? 'flex' : 'none';

    if (el.rightPanelStep1) el.rightPanelStep1.style.display = (step === 1) ? 'flex' : 'none';
    if (el.rightPanelStep2) el.rightPanelStep2.style.display = (step === 2) ? 'flex' : 'none';
    if (el.rightPanelStep3) el.rightPanelStep3.style.display = (step === 3) ? 'flex' : 'none';

    if (el.stepperStep1) el.stepperStep1.className = 'stepper-step ' + (step === 1 ? 'active' : 'completed');
    if (el.stepperStep2) {
      el.stepperStep2.className = 'stepper-step ' + (step === 2 ? 'active' : (step > 2 ? 'completed' : ''));
      el.stepperStep2.style.opacity = step >= 2 ? '1' : '0.6';
    }
    if (el.stepperStep3) {
      el.stepperStep3.className = 'stepper-step ' + (step === 3 ? 'active' : '');
      el.stepperStep3.style.opacity = step >= 3 ? '1' : '0.45';
    }

    if (el.canvasLayersBar) {
      el.canvasLayersBar.style.display = (step === 1) ? 'none' : 'flex';
    }

    if (step !== 2 && state.isDrawingRoad) toggleDrawingMode(false);
    if (state.currentData) renderSvgWorld(state.currentData);
    setCanvasView(step === 3 ? '3d' : 'svg');
  }

  // --- PAYLOAD & SITE PREVIEW ---
  function getCoordsTextForPayload() {
    return (state.gpzu_coordinates || (el.textareaCoords ? el.textareaCoords.value : '') || '').trim();
  }

  function getPayload() {
    const payload = {
      site_mode: state.mode === 'points' ? 'points' : 'cadastre',
      site_rotation: 0.0,
      override_lat: state.userHasMovedSite ? state.override_lat : 0.0,
      override_lon: state.userHasMovedSite ? state.override_lon : 0.0,
      stage: state.currentStep > 1 ? 2 : 1,
      preview_only: true,
      road_preset: state.currentStep === 1 ? 'none' : 'custom',
      uds_mode: 'custom',
      road_width: state.road_width,
      road_setback: state.road_setback,
      road_fillet_radius: state.road_fillet,
      fillet_radius: state.road_fillet,
      block_seed: state.block_seed,
      min_block_area: state.min_block_area,
      custom_roads: [...(state.custom_roads || []), ...(state.frozen_auto_roads || [])]
    };

    if (state.mode === 'cadastre') {
      payload.cad_query = state.cad_query;
    } else {
      payload.gpzu_coordinates = getCoordsTextForPayload();
      if (state.cad_query) payload.cad_query = state.cad_query;
    }
    return payload;
  }

  let previewDebounceTimer = null;
  async function apiPreviewSite(isDirect = false) {
    if (!isDirect) {
      clearTimeout(previewDebounceTimer);
      previewDebounceTimer = setTimeout(() => apiPreviewSite(true), 150);
      return;
    }

    if (state.mode === 'cadastre' && !state.cad_query) {
      initEmptyState();
      return;
    }
    if (state.mode === 'points' && !getCoordsTextForPayload()) {
      initEmptyState();
      return;
    }

    try {
      state.isBusy = true;
      if (el.backendStatusText) el.backendStatusText.textContent = 'Расчёт...';
      const res = await fetch('/api/site-preview', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(getPayload())
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || data.success === false || data.error) {
        const errMsg = data.error || `Ошибка сервера (HTTP ${res.status})`;
        showStep1Error(errMsg);
        if (el.backendStatusText) el.backendStatusText.textContent = 'Ошибка';
        return;
      }

      clearStep1Error();
      if (state.block_seed > 0 && data.roads && Array.isArray(data.roads.roads_items)) {
        state.frozen_auto_roads = data.roads.roads_items
          .filter(it => it && it.is_auto === true && Array.isArray(it.points) && it.points.length >= 2)
          .map(it => ({ ...it }));
      }
      state.currentData = data;
      renderSite(data);
      if (el.backendStatusText) el.backendStatusText.textContent = 'Готов';
    } catch (err) {
      console.error('apiPreviewSite error:', err);
      showStep1Error('Сетевая ошибка при расчёте участка');
      if (el.backendStatusText) el.backendStatusText.textContent = 'Ошибка';
    } finally {
      state.isBusy = false;
    }
  }

  function renderSite(data) {
    if (!data) return;
    if (el.canvasEmptyState) el.canvasEmptyState.style.display = 'none';

    const areaHa = data.site_area_ha ? `${fmtNum(data.site_area_ha)} га` : `${((data.site_area_sqm || 0) / 10000).toFixed(2)} га`;
    const cadNum = data.cadastral_number || state.cad_query || 'Не задан';
    const region = data.region_name || 'РФ';
    const district = data.district_name || data.address || '';

    if (el.hdrParcelBadge) el.hdrParcelBadge.textContent = `${region.split(' ')[0]} • ${areaHa}`;
    if (el.panelHeroArea) el.panelHeroArea.textContent = areaHa;

    if (el.pCad) el.pCad.textContent = cadNum;
    if (el.pAreaHa) el.pAreaHa.textContent = areaHa;
    if (el.pAreaSqm) el.pAreaSqm.textContent = `${fmtInt(data.site_area_sqm || 0)} м²`;
    if (el.pRegion) el.pRegion.textContent = region;
    if (el.pAddress) el.pAddress.textContent = district || '—';

    if (data.site_dimensions && data.site_dimensions.length >= 2) {
      const dimStr = `${Math.round(data.site_dimensions[0])} × ${Math.round(data.site_dimensions[1])} м`;
      if (el.pDimensions) el.pDimensions.textContent = dimStr;
      if (el.labelDimensions) el.labelDimensions.textContent = `Габариты: ${dimStr}`;
    }

    const buildable = data.buildable_area_sqm || Math.round((data.site_area_sqm || 0) * 0.85);
    if (el.pBuildableArea) el.pBuildableArea.textContent = `${fmtInt(buildable)} м²`;

    // Read-only SanPiN insolation zone
    const insolLabel = (data.insolation_zone && data.insolation_zone.label) ? data.insolation_zone.label : '—';
    if (el.step1InsolationZoneLabel) el.step1InsolationZoneLabel.textContent = insolLabel;
    if (el.pInsolationZone) el.pInsolationZone.textContent = insolLabel;

    if (el.verificationCard) {
      el.verificationCard.className = 'verification-card verified';
      if (el.verifTitle) el.verifTitle.textContent = state.isLocked ? 'Участок зафиксирован' : 'Границы загружены';
      if (el.verifDesc) el.verifDesc.textContent = `Площадь ${areaHa}. Переходите к нарезке УДС.`;
    }

    if (data.geo_center) {
      const { lat, lon } = data.geo_center;
      if (el.labelCoords) el.labelCoords.textContent = `WGS-84: [${lat.toFixed(5)}, ${lon.toFixed(5)}]`;
    }

    if (el.compassSvg) el.compassSvg.style.transform = 'rotate(0deg)';

    if (el.btnLockSite) {
      el.btnLockSite.style.opacity = '1';
      el.btnLockSite.style.pointerEvents = 'auto';
    }

    renderSvgWorld(data);
    renderStep2Roads(data);
    if (data.viewer_3d_data && state.activeView === '3d') {
      sync3dViewer(data.viewer_3d_data);
    }
  }

  // --- 2D SVG ROADS RENDERER (USER AXES vs AUTO BSP DASHED) ---
  function renderRoadsToSvgLayers(roads) {
    const { siteToSvg } = getCoordHelpers();
    const items = (roads && Array.isArray(roads.roads_items)) ? roads.roads_items : [];
    const geoFeatures = (roads && roads.roads_geojson && Array.isArray(roads.roads_geojson.features))
      ? roads.roads_geojson.features
      : [];

    const autoRoads = items.filter(it => it && it.is_auto === true && Array.isArray(it.points) && it.points.length >= 2);
    const userRoads = items.filter(it => it && !it.is_auto);
    const hasAutoOnly = autoRoads.length > 0 && userRoads.length === 0;

    // 1. Corridor (solid asphalt fill ONLY for user-drawn roads, never for is_auto)
    if (el.svgRoadCorridorLayer) {
      let cMarkup = '';
      const corridorPath = roads
        ? (roads.user_corridor_path !== undefined
            ? roads.user_corridor_path
            : (!hasAutoOnly ? roads.corridor_path : ''))
        : '';
      if (corridorPath) {
        cMarkup = `<path id="cad-roads-corridor" d="${corridorPath}" fill="#1e293b" stroke="#94a3b8" stroke-width="2.5" />`;
      }
      el.svgRoadCorridorLayer.innerHTML = cMarkup;
    }

    // 2. Buffer (only for user-drawn roads, never for is_auto)
    if (el.svgRoadBufferLayer) {
      let bufMarkup = '';
      const bufferPath = roads
        ? (roads.user_buffer_path !== undefined
            ? roads.user_buffer_path
            : (!hasAutoOnly ? roads.buffer_path : ''))
        : '';
      if (bufferPath) {
        bufMarkup = `<path id="cad-roads-buffer" d="${bufferPath}" fill="rgba(245, 158, 11, 0.08)" stroke="#f59e0b" stroke-width="1.5" stroke-dasharray="6,4" />`;
      }
      el.svgRoadBufferLayer.innerHTML = bufMarkup;
    }

    // 3. Centerlines: distinguish is_auto: true (dashed) from user-drawn main axes
    if (el.svgRoadCenterlinesLayer) {
      let clMarkup = '';
      if (items.length > 0) {
        items.forEach(it => {
          if (!Array.isArray(it.points) || it.points.length < 2) return;
          const d = it.points.map((pt, idx) => {
            const [sx, sy] = siteToSvg(pt[0], pt[1]);
            return `${idx === 0 ? 'M' : 'L'} ${sx.toFixed(1)} ${sy.toFixed(1)}`;
          }).join(' ');
          if (it.is_auto) {
            clMarkup += `<path class="cad-centerline cad-auto-road" d="${d}" fill="none" stroke="#94a3b8" stroke-width="2" stroke-dasharray="8,5" />`;
          } else {
            clMarkup += `<path class="cad-centerline cad-user-road" d="${d}" fill="none" stroke="#fbbf24" stroke-width="2.5" />`;
          }
        });
      } else if (geoFeatures.length > 0) {
        geoFeatures.forEach(feat => {
          const props = feat.properties || {};
          if (props.type !== 'road_centerline' || !feat.geometry) return;
          const coords = feat.geometry.coordinates || [];
          const lines = feat.geometry.type === 'MultiLineString' ? coords : [coords];
          lines.forEach(line => {
            if (!Array.isArray(line) || line.length < 2) return;
            const d = line.map((pt, idx) => {
              const [sx, sy] = siteToSvg(pt[0], pt[1]);
              return `${idx === 0 ? 'M' : 'L'} ${sx.toFixed(1)} ${sy.toFixed(1)}`;
            }).join(' ');
            if (props.is_auto) {
              clMarkup += `<path class="cad-centerline cad-auto-road" d="${d}" fill="none" stroke="#94a3b8" stroke-width="2" stroke-dasharray="8,5" />`;
            } else {
              clMarkup += `<path class="cad-centerline cad-user-road" d="${d}" fill="none" stroke="#fbbf24" stroke-width="2.5" />`;
            }
          });
        });
      } else if (roads && roads.centerlines_paths) {
        roads.centerlines_paths.forEach(p => {
          clMarkup += `<path class="cad-centerline" d="${p}" fill="none" stroke="#fbbf24" stroke-width="2" stroke-dasharray="8,5" />`;
        });
      }
      el.svgRoadCenterlinesLayer.innerHTML = clMarkup;
    }
  }

  function renderSvgWorld(data) {
    if (!data) return;
    const isStep1 = (state.currentStep === 1);
    updateSvgBasemap();

    if (el.svgSiteBoundLayer) {
      el.svgSiteBoundLayer.innerHTML = data.site_path
        ? `<path id="cad-site-bound" d="${data.site_path}" fill="rgba(56, 189, 248, 0.06)" stroke="#38bdf8" stroke-width="2.5" />`
        : '';
    }

    const roads = isStep1 ? null : data.roads;
    renderRoadsToSvgLayers(roads);

    if (el.svgSubBlocksLayer) {
      let sbMarkup = '';
      if (!isStep1 && roads && roads.sub_blocks_data && roads.sub_blocks_data.length > 0) {
        roads.sub_blocks_data.forEach(b => {
          sbMarkup += `<path class="sub-block-poly" data-block-idx="${b.index}" d="${b.path}" fill="rgba(16, 185, 129, 0.12)" stroke="#10b981" stroke-width="2" />`;
          if (b.centroid_svg && b.centroid_svg.length >= 2) {
            sbMarkup += `
              <g class="sub-block-badge" data-block-idx="${b.index}" transform="translate(${b.centroid_svg[0]}, ${b.centroid_svg[1]})" style="pointer-events: none;">
                <circle r="14" fill="#0f172a" stroke="#10b981" stroke-width="1.8" />
                <text text-anchor="middle" dy="4" fill="#10b981" font-size="11" font-weight="bold">${b.index}</text>
                <rect x="-32" y="18" width="64" height="18" rx="4" fill="#0f172a" stroke="rgba(255,255,255,0.18)" stroke-width="1" />
                <text text-anchor="middle" dy="31" fill="#f8fafc" font-size="10" font-family="Onest, sans-serif">${fmtNum2(b.area_ha)} га</text>
              </g>`;
          }
        });
      } else if (!isStep1 && data.buildable_path) {
        sbMarkup = `<path id="cad-setback-bound" d="${data.buildable_path}" fill="rgba(16, 185, 129, 0.08)" stroke="#10b981" stroke-width="1.8" stroke-dasharray="6,4" />`;
      }
      el.svgSubBlocksLayer.innerHTML = sbMarkup;
    }

    if (!isStep1) {
      renderOptimisticRoads();
      renderCustomRoadHandles();
      if (!state.currentScenario) {
        if (el.svgBuildingsLayer) el.svgBuildingsLayer.innerHTML = '';
        if (el.svgSectionsLayer) el.svgSectionsLayer.innerHTML = '';
        if (el.svgFireSafetyLayer) el.svgFireSafetyLayer.innerHTML = '';
      }
    } else {
      if (el.svgRoadHandlesLayer) el.svgRoadHandlesLayer.innerHTML = '';
      if (el.svgBuildingsLayer) el.svgBuildingsLayer.innerHTML = '';
      if (el.svgSectionsLayer) el.svgSectionsLayer.innerHTML = '';
      if (el.svgFireSafetyLayer) el.svgFireSafetyLayer.innerHTML = '';
    }

    fitSvgToViewport(data.svg_viewbox || '0 0 1000 700');
  }

  // --- STEP 2: TERRITORY BALANCE & SUB-BLOCKS ---
  function pluralBlocks(n) {
    if (n % 10 === 1 && n % 100 !== 11) return 'квартал';
    if ([2, 3, 4].includes(n % 10) && ![12, 13, 14].includes(n % 100)) return 'квартала';
    return 'кварталов';
  }

  function renderStep2Roads(data) {
    const r = (data && data.roads) || {};
    const siteSqm = data.site_area_sqm || 0;
    const roadsSqm = r.roads_area_sqm || 0;
    const bufSqm = r.buffer_area_sqm || 0;
    const blocksSqm = r.blocks_area_sqm || data.buildable_area_sqm || siteSqm;
    const subBlocks = r.sub_blocks_data || [];
    const bCount = r.blocks_count || subBlocks.length || 1;
    const totalLen = r.total_road_length_m || 0;

    if (el.panelHeroBlocks) el.panelHeroBlocks.textContent = `${bCount} ${pluralBlocks(bCount)}`;
    if (el.verifBlocksCount) el.verifBlocksCount.textContent = bCount;
    if (el.tbBlocksBadge) el.tbBlocksBadge.textContent = `${bCount} ${pluralBlocks(bCount)}`;

    if (el.tbSiteArea) el.tbSiteArea.textContent = `${fmtInt(siteSqm)} м²`;
    if (el.tbRoadsArea) el.tbRoadsArea.textContent = `${fmtInt(roadsSqm)} м²`;
    if (el.tbRoadsShare) el.tbRoadsShare.textContent = siteSqm > 0 ? `${((roadsSqm / siteSqm) * 100).toFixed(1)}%` : '0%';
    if (el.tbBufferArea) el.tbBufferArea.textContent = `${fmtInt(bufSqm)} м²`;
    if (el.tbBlocksArea) el.tbBlocksArea.textContent = `${fmtInt(blocksSqm)} м²`;
    if (el.tbBlocksShare) el.tbBlocksShare.textContent = siteSqm > 0 ? `${((blocksSqm / siteSqm) * 100).toFixed(1)}%` : '—';
    if (el.tbRoadsLength) el.tbRoadsLength.textContent = `${fmtInt(totalLen)} м`;
    if (el.tbBlocksCount) el.tbBlocksCount.textContent = `${bCount} шт.`;

    if (el.tbodySubBlocks) {
      if (subBlocks.length === 0) {
        el.tbodySubBlocks.innerHTML = '<tr><td colspan="3" style="text-align:center; color:var(--text-muted); padding:10px;">1 единый массив</td></tr>';
      } else {
        el.tbodySubBlocks.innerHTML = subBlocks.map(b => {
          const share = siteSqm > 0 ? ((b.area_sqm / siteSqm) * 100).toFixed(1) : '—';
          return `<tr data-block-idx="${b.index}">
            <td style="font-weight:700; color:var(--accent);">№${b.index}</td>
            <td style="text-align:right; font-variant-numeric:tabular-nums;">${fmtInt(b.area_sqm)} м²</td>
            <td style="text-align:right; font-variant-numeric:tabular-nums;">${share}%</td>
          </tr>`;
        }).join('');
      }
    }
  }

  // --- STEP 2: MANUAL ROAD DRAWING ---
  function calcRoadLength(pts) {
    let total = 0;
    for (let i = 0; i < pts.length - 1; i++) {
      total += Math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]);
    }
    return total;
  }

  function updateCustomRoadsUI() {
    if (el.valCustomCount) el.valCustomCount.textContent = `${state.custom_roads.length} улиц`;
    if (!el.customRoadsList) return;
    if (state.custom_roads.length === 0) {
      el.customRoadsList.innerHTML = '';
      return;
    }
    el.customRoadsList.innerHTML = state.custom_roads.map((r, idx) => `
      <div class="custom-road-item">
        <div style="display:flex; justify-content:space-between; align-items:center;">
          <span style="font-weight:600; font-size:11.5px;">${escapeHtml(r.name || `Улица ${idx + 1}`)} (${fmtNum(calcRoadLength(r.points || []))} м)</span>
          <button type="button" class="angle-btn btn-del-road" data-idx="${idx}" style="padding:2px 6px; font-size:11px; color:var(--danger); display:inline-flex; align-items:center;" aria-label="Удалить улицу"><svg class="bp-icon" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M18 6L6 18M6 6l12 12"/></svg></button>
        </div>
      </div>
    `).join('');

    el.customRoadsList.querySelectorAll('.btn-del-road').forEach(btn => {
      btn.addEventListener('click', () => {
        const idx = parseInt(btn.dataset.idx, 10);
        state.custom_roads.splice(idx, 1);
        state.block_seed = 0;
        if (el.valBlockSeed) el.valBlockSeed.textContent = 'Вариант #0';
        updateCustomRoadsUI();
        apiPreviewSite(true);
      });
    });
  }

  function renderOptimisticRoads() {
    if (!el.svgRoadDrawingLayer) return;
    const { siteToSvg } = getCoordHelpers();
    let html = '';
    (state.custom_roads || []).forEach(r => {
      const pts = r.points || [];
      if (pts.length < 2) return;
      const d = pts.map((p, i) => {
        const [sx, sy] = siteToSvg(p[0], p[1]);
        return `${i === 0 ? 'M' : 'L'} ${sx.toFixed(1)} ${sy.toFixed(1)}`;
      }).join(' ');
      html += `<path d="${d}" fill="none" stroke="#38bdf8" stroke-width="2" stroke-opacity="0.7" />`;
    });
    el.svgRoadDrawingLayer.innerHTML = html;
  }

  function renderCustomRoadHandles() {
    if (!el.svgRoadHandlesLayer) return;
    const { siteToSvg } = getCoordHelpers();
    let html = '';
    (state.custom_roads || []).forEach((r, rIdx) => {
      (r.points || []).forEach((pt, pIdx) => {
        const [sx, sy] = siteToSvg(pt[0], pt[1]);
        html += `<circle class="road-vertex-handle" data-ridx="${rIdx}" data-pidx="${pIdx}" cx="${sx.toFixed(1)}" cy="${sy.toFixed(1)}" r="5" fill="#fbbf24" stroke="#0f172a" stroke-width="1.5" style="cursor:grab;" />`;
      });
    });
    el.svgRoadHandlesLayer.innerHTML = html;

    el.svgRoadHandlesLayer.querySelectorAll('.road-vertex-handle').forEach(c => {
      c.addEventListener('mousedown', e => {
        if (e.button !== 0 || state.isDrawingRoad) return;
        e.stopPropagation();
        state.activeHandleDrag = {
          roadIdx: parseInt(c.dataset.ridx, 10),
          ptIdx: parseInt(c.dataset.pidx, 10)
        };
      });
    });
  }

  function toggleDrawingMode(active) {
    state.isDrawingRoad = active;
    state.drawingRoadPoints = [];
    if (el.btnDrawRoad) el.btnDrawRoad.classList.toggle('active', active);
    if (el.btnDrawText) el.btnDrawText.textContent = active ? 'Завершите линию (Enter)' : 'Начертить улицу на плане';
    if (el.btnFinishCurrentRoad) el.btnFinishCurrentRoad.style.display = active ? 'flex' : 'none';
    if (el.svgCanvas) el.svgCanvas.style.cursor = active ? 'crosshair' : 'default';
    if (active) setCanvasView('svg');
    renderOptimisticRoads();
  }

  function finishCurrentRoad() {
    if (!state.isDrawingRoad) return;
    if (state.drawingRoadPoints.length >= 2) {
      state.custom_roads.push({
        name: `Улица ${state.custom_roads.length + 1}`,
        category: 'local',
        width: state.road_width,
        setback: state.road_setback,
        points: state.drawingRoadPoints.slice(),
        is_auto: false
      });
      state.block_seed = 0;
      if (el.valBlockSeed) el.valBlockSeed.textContent = 'Вариант #0';
      state.currentScenario = null;
      updateCustomRoadsUI();
      apiPreviewSite(true);
    }
    toggleDrawingMode(false);
  }

  function renderDrawingPreview(curSvgX, curSvgY) {
    if (!el.svgRoadDrawingLayer || !state.isDrawingRoad) return;
    const { siteToSvg } = getCoordHelpers();
    const pts = state.drawingRoadPoints.map(p => siteToSvg(p[0], p[1]));
    if (pts.length === 0) return;
    let d = pts.map((p, i) => `${i === 0 ? 'M' : 'L'} ${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join(' ');
    if (curSvgX !== undefined && curSvgY !== undefined) {
      d += ` L ${curSvgX.toFixed(1)} ${curSvgY.toFixed(1)}`;
    }
    el.svgRoadDrawingLayer.innerHTML = `<path d="${d}" fill="none" stroke="#fbbf24" stroke-width="3" stroke-dasharray="6,4" />`;
  }

  // --- STEP 3: GENERATE & VARIANTS ---
  function buildGeneratePayload() {
    return {
      site_mode: state.mode === 'points' ? 'points' : 'cadastre',
      cad_query: (state.cad_query || '').trim(),
      gpzu_coordinates: state.mode === 'points' ? getCoordsTextForPayload() : undefined,
      site_rotation: 0.0,
      override_lat: state.userHasMovedSite ? state.override_lat : 0.0,
      override_lon: state.userHasMovedSite ? state.override_lon : 0.0,
      max_building_height_m: state.max_building_height_m,
      building_gap: state.building_gap,
      max_sections: state.max_sections,
      max_bcr: state.max_bcr / 100.0,
      typology: 'STREET_FRONT',
      road_preset: 'custom',
      uds_mode: 'custom',
      road_width: state.road_width,
      road_setback: state.road_setback,
      road_fillet_radius: state.road_fillet,
      fillet_radius: state.road_fillet,
      block_seed: state.block_seed,
      min_block_area: state.min_block_area,
      custom_roads: [...(state.custom_roads || []), ...(state.frozen_auto_roads || [])],
      surrounding_height_overrides: state.surrounding_height_overrides || {},
      stage: 2,
      site_locked: true
    };
  }

  let calcProgressInterval = null;
  function startCalcProgress() {
    if (!el.canvasLoadingOverlay) return;
    el.canvasLoadingOverlay.style.display = 'flex';
    let pct = 5;
    let serverPct = 5;
    if (el.calcProgressPctBadge) el.calcProgressPctBadge.textContent = `${pct}%`;
    if (el.calcProgressBarFill) el.calcProgressBarFill.style.width = `${pct}%`;
    clearInterval(calcProgressInterval);
    calcProgressInterval = setInterval(async () => {
      try {
        const resp = await fetch('/api/progress', { cache: 'no-store' });
        if (resp.ok) {
          const data = await resp.json();
          if (data.active && typeof data.percent === 'number' && data.percent > serverPct) {
            serverPct = Math.min(99, data.percent);
          }
        }
      } catch (_) {}
      // Плавно подтягиваемся к реальному этапу или чуть вперёд (+6%), не упираясь в 90% в начале
      const softCap = Math.min(98, serverPct + 6);
      pct = Math.max(pct, serverPct);
      if (pct < softCap) pct += 1;
      if (el.calcProgressPctBadge) el.calcProgressPctBadge.textContent = `${pct}%`;
      if (el.calcProgressBarFill) el.calcProgressBarFill.style.width = `${pct}%`;
    }, 450);
  }

  function stopCalcProgress() {
    clearInterval(calcProgressInterval);
    calcProgressInterval = null;
    if (el.calcProgressPctBadge) el.calcProgressPctBadge.textContent = '100%';
    if (el.calcProgressBarFill) el.calcProgressBarFill.style.width = '100%';
    setTimeout(() => {
      if (el.canvasLoadingOverlay) el.canvasLoadingOverlay.style.display = 'none';
    }, 180);
  }

  async function apiGenerateLayout() {
    if (el.floatingRecalcWrap) el.floatingRecalcWrap.style.display = 'none';
    state.isGenerating = true;
    startCalcProgress();
    if (el.btnGenerateLayout) {
      el.btnGenerateLayout.disabled = true;
      const lbl = el.btnGenerateLayout.querySelector('.bp-btn-label');
      if (lbl) lbl.textContent = 'Идёт расчёт...';
      else el.btnGenerateLayout.textContent = 'Идёт расчёт...';
    }
    if (el.btnRecalcStep3) {
      el.btnRecalcStep3.disabled = true;
      const lbl = el.btnRecalcStep3.querySelector('.bp-btn-label');
      if (lbl) lbl.textContent = 'Идёт расчёт...';
      else el.btnRecalcStep3.textContent = 'Идёт расчёт...';
    }

    try {
      const res = await fetch('/api/generate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(buildGeneratePayload())
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || data.error) {
        throw new Error(data.error || `HTTP ${res.status}`);
      }
      renderGeneratedLayout(data, false);
      setStep(3);
      setCanvasView('3d');
    } catch (err) {
      console.error('apiGenerateLayout error:', err);
      alert('Ошибка расчёта застройки: ' + err.message);
    } finally {
      stopCalcProgress();
      state.isGenerating = false;
      if (el.btnGenerateLayout) {
        el.btnGenerateLayout.disabled = false;
        const lbl = el.btnGenerateLayout.querySelector('.bp-btn-label');
        if (lbl) lbl.textContent = 'Рассчитать застройку';
        else el.btnGenerateLayout.textContent = 'Рассчитать застройку';
      }
      if (el.btnRecalcStep3) {
        el.btnRecalcStep3.disabled = false;
        const lbl = el.btnRecalcStep3.querySelector('.bp-btn-label');
        if (lbl) lbl.textContent = 'Пересчитать';
        else el.btnRecalcStep3.textContent = 'Пересчитать';
      }
    }
  }

  function render3dScenariosDock(scenarios, activeIdx = 0) {
    if (!el.dock3dScenarios || !el.dockScenarioButtons) return;
    if (!scenarios || scenarios.length <= 1) {
      el.dock3dScenarios.style.display = 'none';
      return;
    }
    el.dock3dScenarios.style.display = 'flex';
    el.dockScenarioButtons.innerHTML = scenarios.map((v, i) => {
      const isActive = (i === activeIdx);
      const label = v.variant_name || `Вариант ${i + 1}`;
      const gfa = v.tep ? v.tep.gfa : v.gfa;
      return `<button type="button" class="dock-variant-btn ${isActive ? 'active' : ''}" data-idx="${i}" title="${escapeHtml(label)}: GFA ${fmtNum(gfa)} м²">${escapeHtml(label)}</button>`;
    }).join('');

    el.dockScenarioButtons.querySelectorAll('.dock-variant-btn').forEach(btn => {
      btn.addEventListener('click', e => {
        e.stopPropagation();
        switchScenarioVariant(parseInt(btn.dataset.idx, 10));
      });
    });
  }

  function switchScenarioVariant(idx) {
    if (!state.currentScenarios || !state.currentScenarios[idx]) return;
    state.activeVariantIndex = idx;
    renderGeneratedLayout(state.currentScenarios[idx], true);

    if (el.dockScenarioButtons) {
      el.dockScenarioButtons.querySelectorAll('.dock-variant-btn').forEach(btn => {
        btn.classList.toggle('active', parseInt(btn.dataset.idx, 10) === idx);
      });
    }

    fetch('/api/activate-variant', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ index: idx })
    }).catch(err => console.warn('activate-variant failed:', err));
  }

  function renderInsolationSummary(insol, v3dData = null) {
    const surrCnt = (insol && insol.surrounding_count != null)
      ? insol.surrounding_count
      : (v3dData && v3dData.surroundings && Array.isArray(v3dData.surroundings.features)
          ? v3dData.surroundings.features.length
          : null);
    if (el.tepInsolSurr) {
      if (surrCnt === null) {
        el.tepInsolSurr.textContent = '—';
        el.tepInsolSurr.style.color = '';
      } else if (surrCnt > 0) {
        el.tepInsolSurr.textContent = `Учтено (${surrCnt} зд.)`;
        el.tepInsolSurr.style.color = 'var(--success)';
      } else {
        el.tepInsolSurr.textContent = '0 зд. (не найдено / офлайн)';
        el.tepInsolSurr.style.color = 'var(--warning)';
      }
    }

    if (!insol || insol.compliance_rate_percent == null) {
      if (el.badgeInsolStatus) { el.badgeInsolStatus.textContent = '—'; el.badgeInsolStatus.className = 'badge-status'; }
      if (el.tepInsolPct) el.tepInsolPct.textContent = '— %';
      if (el.tepInsolNorm) el.tepInsolNorm.textContent = '—';
      if (el.tepInsolSurrImpact) el.tepInsolSurrImpact.textContent = '—';
      return;
    }

    const rate = insol.compliance_rate_percent;
    const isOk = !!insol.sanpin_compliant;
    const reqH = insol.required_hours || 2.0;

    if (el.badgeInsolStatus) {
      el.badgeInsolStatus.textContent = isOk ? 'В норме' : 'Дефицит';
      el.badgeInsolStatus.className = isOk ? 'badge-status badge-ok' : 'badge-status badge-warn';
    }
    if (el.tepInsolPct) {
      el.tepInsolPct.textContent = `${rate}%`;
      el.tepInsolPct.style.color = isOk ? 'var(--success)' : 'var(--danger)';
    }
    if (el.tepInsolNorm) {
      el.tepInsolNorm.textContent = `≥ ${reqH.toFixed(1)} ч`;
    }

    const surr = insol.surrounding_impact;
    if (el.tepInsolSurrImpact) {
      if (surr && surr.affected_buildings_count > 0) {
        const crit = surr.critical_violations || 0;
        el.tepInsolSurrImpact.textContent = crit > 0
          ? `Нарушений: ${crit} (из ${surr.affected_buildings_count})`
          : `Норма (${surr.affected_buildings_count} зд.)`;
        el.tepInsolSurrImpact.style.color = crit > 0 ? 'var(--danger)' : 'var(--success)';
      } else {
        el.tepInsolSurrImpact.textContent = 'Норма соблюдена';
        el.tepInsolSurrImpact.style.color = 'var(--success)';
      }
    }
  }

  function renderGeneratedLayout(data, isVariantSwitch = false) {
    if (!data) return;
    state.currentScenario = data;

    if (!isVariantSwitch) {
      state.currentScenarios = (data.variants && data.variants.length > 0) ? data.variants : [data];
      state.activeVariantIndex = data.active_variant_index || 0;
      render3dScenariosDock(state.currentScenarios, state.activeVariantIndex);
    }

    const bCount = (data.buildings || []).length;
    const sCount = (data.sections || []).length;
    if (el.verifTitleStep3) el.verifTitleStep3.textContent = data.variant_name ? `Вариант: ${data.variant_name}` : 'Застройка рассчитана';
    if (el.verifBuildingsCount) el.verifBuildingsCount.textContent = bCount;
    if (el.verifSectionsCount) el.verifSectionsCount.textContent = sCount;
    if (el.valBuildingsCountBadge) el.valBuildingsCountBadge.textContent = `${bCount} корп.`;

    const tep = data.tep || {};
    const bd = tep.apartments_breakdown || {};
    if (el.tepGfa) el.tepGfa.textContent = tep.gfa ? `${fmtNum(tep.gfa)} м²` : '—';
    if (el.tepLiving) el.tepLiving.textContent = tep.residential_area ? `${fmtNum(tep.residential_area)} м²` : '—';
    if (el.tepComm) el.tepComm.textContent = tep.commercial_area != null ? `${fmtNum(tep.commercial_area)} м²` : '—';
    if (el.tepFootprint) el.tepFootprint.textContent = tep.building_area ? `${fmtNum(tep.building_area)} м²` : '—';
    if (el.tepBcr) el.tepBcr.textContent = tep.bcr != null ? `${(tep.bcr * 100).toFixed(1)}%` : '—';
    if (el.tepFar) el.tepFar.textContent = tep.far != null ? tep.far.toFixed(2) : '—';
    if (el.tepPop) el.tepPop.textContent = tep.population ? `${fmtInt(Math.round(tep.population))} чел.` : '—';
    if (el.tepApts) el.tepApts.textContent = tep.apartments_total ? `${fmtInt(tep.apartments_total)} шт.` : '—';
    if (el.tepBuildingsSections) el.tepBuildingsSections.textContent = `${bCount} / ${sCount}`;

    if (el.tepAptStudio) el.tepAptStudio.textContent = bd.studio != null ? fmtInt(bd.studio) : '—';
    if (el.tepApt1k) el.tepApt1k.textContent = bd['1k'] != null ? fmtInt(bd['1k']) : '—';
    if (el.tepApt2k) el.tepApt2k.textContent = bd['2k'] != null ? fmtInt(bd['2k']) : '—';
    if (el.tepApt3k) el.tepApt3k.textContent = bd['3k'] != null ? fmtInt(bd['3k']) : '—';
    if (el.tepApt4k) el.tepApt4k.textContent = bd['4k'] != null ? fmtInt(bd['4k']) : '—';

    renderInsolationSummary(data.insolation, data.viewer_3d_data);

    if (el.tbodyBuildingsExplication) {
      if (data.buildings && data.buildings.length > 0) {
        el.tbodyBuildingsExplication.innerHTML = data.buildings.map(b => `
          <tr style="border-bottom: 1px solid var(--border-default);">
            <td style="padding: 6px 8px; font-weight: 600;">${escapeHtml(b.name || b.id)}</td>
            <td style="padding: 6px 8px; text-align: center; color: var(--accent); font-weight: 600;">${b.floors} эт.</td>
            <td style="padding: 6px 8px; text-align: right; font-variant-numeric: tabular-nums;">${fmtNum(b.total_gfa || 0)}</td>
            <td style="padding: 6px 8px; text-align: right; font-variant-numeric: tabular-nums;">${fmtInt(b.apartments_total || 0)}</td>
          </tr>
        `).join('');
      } else {
        el.tbodyBuildingsExplication.innerHTML = '<tr><td colspan="4" style="text-align:center; color:var(--text-muted); padding:12px;">Корпуса не размещены</td></tr>';
      }
    }

    if (data.roads) {
      renderRoadsToSvgLayers(data.roads);
    }

    if (el.svgFireSafetyLayer) {
      let fireMarkup = '';
      const fs = data.fire_safety;
      if (fs) {
        if (fs.fire_roads_path) {
          fireMarkup += `<path class="cad-fire-turnaround" d="${fs.fire_roads_path}" style="pointer-events:none;" />`;
        }
        if (fs.fire_turnarounds_path) {
          fireMarkup += `<path class="cad-fire-turnaround" d="${fs.fire_turnarounds_path}" style="pointer-events:none;" />`;
        }
        if (Array.isArray(fs.fire_centerlines_paths)) {
          fs.fire_centerlines_paths.forEach(p => {
            if (p) {
              fireMarkup += `<path class="cad-fire-road" d="${p}" style="pointer-events:none;" />`;
            }
          });
        }
      }
      el.svgFireSafetyLayer.innerHTML = fireMarkup;
    }

    if (el.svgBuildingsLayer) {
      let bMarkup = '';
      (data.buildings || []).forEach(b => {
        if (b.path) {
          bMarkup += `<path class="cad-building-poly" data-building-id="${escapeHtml(b.id)}" d="${b.path}" fill="rgba(15, 23, 42, 0.85)" stroke="#0284c7" stroke-width="2.5"><title>${escapeHtml(b.name || b.id)}: ${b.floors} эт.</title></path>`;
        }
      });
      el.svgBuildingsLayer.innerHTML = bMarkup;
      el.svgBuildingsLayer.querySelectorAll('.cad-building-poly').forEach(p => {
        p.addEventListener('click', ev => {
          ev.stopPropagation();
          const bId = p.dataset.buildingId;
          const bld = (state.currentScenario && state.currentScenario.buildings || []).find(b => String(b.id) === String(bId));
          const firstSec = (state.currentScenario && state.currentScenario.sections || []).find(s => String(s.building_id) === String(bId));
          if (firstSec) renderSectionInspector(firstSec.id);
          showSvgBuildingPopover(firstSec || null, bld || null, ev);
        });
      });
    }

    if (el.svgSectionsLayer) {
      let sMarkup = '';
      (data.sections || []).forEach(s => {
        if (s.path) {
          sMarkup += `<path class="cad-section-poly" data-section-id="${escapeHtml(s.id)}" d="${s.path}" fill="rgba(56, 189, 248, 0.18)" stroke="#38bdf8" stroke-width="1.2" style="cursor:pointer;"><title>${escapeHtml(s.building_name || '')} — ${escapeHtml(s.type_name || s.label || s.id)} (${s.floors} эт.)</title></path>`;
        }
      });
      el.svgSectionsLayer.innerHTML = sMarkup;
      el.svgSectionsLayer.querySelectorAll('.cad-section-poly').forEach(p => {
        p.addEventListener('click', ev => {
          ev.stopPropagation();
          const secId = p.dataset.sectionId;
          renderSectionInspector(secId);
          const sec = (state.currentScenario && state.currentScenario.sections || []).find(s => String(s.id) === String(secId));
          const bld = sec ? (state.currentScenario.buildings || []).find(b => String(b.id) === String(sec.building_id)) : null;
          showSvgBuildingPopover(sec || null, bld || null, ev);
        });
      });
    }

    hideSvgBuildingPopover();

    if (data.viewer_3d_data) {
      sync3dViewer(data.viewer_3d_data);
    }
    applyLayerVisibility();
  }

  function hideSvgBuildingPopover() {
    if (el.svgBuildingPopover) {
      el.svgBuildingPopover.style.display = 'none';
      el.svgBuildingPopover.innerHTML = '';
    }
  }

  function getSectionInsolationSummary(sec, bld) {
    const scen = state.currentScenario;
    if (!scen) return '—';
    const facets = scen.viewer_3d_data && scen.viewer_3d_data.insolation_facets && scen.viewer_3d_data.insolation_facets.features;
    if (Array.isArray(facets) && facets.length > 0) {
      const bId = sec ? sec.building_id : (bld ? bld.id : null);
      const secIdx0 = sec && sec.section_index != null ? (sec.section_index - 1) : null;
      const matched = facets.filter(f => {
        const fp = f.properties || {};
        if (bId != null && String(fp.building_id) !== String(bId)) return false;
        if (secIdx0 != null && fp.section_index != null && Number(fp.section_index) !== Number(secIdx0)) return false;
        return true;
      });
      if (matched.length > 0) {
        const okCnt = matched.filter(f => f.properties && f.properties.is_compliant).length;
        const pct = Math.round((okCnt / matched.length) * 100);
        const color = pct >= 75 ? 'var(--success, #059669)' : 'var(--danger, #dc2626)';
        return `<span style="color:${color}; font-weight:700;">${pct}% (${okCnt}/${matched.length} фас.)</span>`;
      }
    }
    const insol = scen.insolation;
    if (insol && insol.compliance_rate_percent != null) {
      const ok = !!insol.sanpin_compliant;
      const color = ok ? 'var(--success, #059669)' : 'var(--danger, #dc2626)';
      return `<span style="color:${color}; font-weight:700;">${insol.compliance_rate_percent}% (${ok ? 'норма' : 'дефицит'})</span>`;
    }
    return '—';
  }

  function showSvgBuildingPopover(sec, bld, ev) {
    const pop = el.svgBuildingPopover;
    const pane = el.canvasPanes && el.canvasPanes.svg;
    if (!pop || !pane || (!sec && !bld)) return;

    const title = sec
      ? `${sec.building_name || sec.building_id || 'Корпус'} — ${sec.label || sec.id}`
      : (bld.name || bld.id || 'Корпус');
    const typeName = sec
      ? `${sec.type_name || sec.type_id || '—'}${sec.category_label ? ` (${sec.category_label})` : ''}`
      : `${bld.sections_count || '—'} секц.`;
    const floors = sec ? sec.floors : bld.floors;
    const heightM = sec ? sec.height_m : (bld.height_m || (floors ? round1(floors * 3.1) : '—'));
    const areaText = sec
      ? `${fmtNum(sec.footprint_area)} м² (GFA ${fmtNum(sec.gfa)} м²)`
      : `${fmtNum(bld.building_area)} м² (GFA ${fmtNum(bld.total_gfa)} м²)`;
    const insolHtml = getSectionInsolationSummary(sec, bld);

    const checkCode = String((sec && (sec.section_code || sec.type_name || sec.type_id || sec.label)) || (bld && (bld.name || bld.id)) || '');
    const isSh1 = (sec && sec.has_bim != null) ? !!sec.has_bim : /Ш1(\b|[-_.\s]|$)/i.test(checkCode);
    const bimBtnHtml = isSh1
      ? `<button type="button" class="svg-building-popover-bim-btn" id="btn-2d-popup-bim-viewer">Ознакомиться с BIM-моделью</button>`
      : '';

    pop.innerHTML = `
      <div class="svg-building-popover-hdr">
        <div class="svg-building-popover-title">${escapeHtml(title)}</div>
        <button type="button" class="svg-building-popover-close" id="btn-close-svg-popover" aria-label="Закрыть">&times;</button>
      </div>
      <div class="svg-building-popover-row"><span class="svg-building-popover-label">Тип секции:</span><span class="svg-building-popover-val">${escapeHtml(typeName)}</span></div>
      <div class="svg-building-popover-row"><span class="svg-building-popover-label">Этажность:</span><span class="svg-building-popover-val">${floors != null ? `${floors} эт.` : '—'}</span></div>
      <div class="svg-building-popover-row"><span class="svg-building-popover-label">Высота:</span><span class="svg-building-popover-val">${heightM != null ? `${heightM} м` : '—'}</span></div>
      <div class="svg-building-popover-row"><span class="svg-building-popover-label">Площадь:</span><span class="svg-building-popover-val">${areaText}</span></div>
      <div class="svg-building-popover-row"><span class="svg-building-popover-label">Инсоляция:</span><span class="svg-building-popover-val">${insolHtml}</span></div>
      ${bimBtnHtml}
    `;

    pop.style.display = 'block';
    const paneRect = pane.getBoundingClientRect();
    const popW = pop.offsetWidth || 260;
    const popH = pop.offsetHeight || 190;
    let left = (ev ? ev.clientX - paneRect.left : paneRect.width / 2) + 12;
    let top = (ev ? ev.clientY - paneRect.top : paneRect.height / 2) - 20;
    if (left + popW > paneRect.width - 12) left = Math.max(12, paneRect.width - popW - 12);
    if (top + popH > paneRect.height - 12) top = Math.max(12, paneRect.height - popH - 12);
    if (top < 12) top = 12;
    if (left < 12) left = 12;
    pop.style.left = `${left}px`;
    pop.style.top = `${top}px`;

    const closeBtn = document.getElementById('btn-close-svg-popover');
    if (closeBtn) {
      closeBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        hideSvgBuildingPopover();
      });
    }
    if (isSh1) {
      const bimBtn = document.getElementById('btn-2d-popup-bim-viewer');
      if (bimBtn) {
        bimBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          openBimViewerModal(floors);
        });
      }
    }
  }

  function renderSectionInspector(secId) {
    if (!el.sectionInspectorBody) return;
    const sections = (state.currentScenario && state.currentScenario.sections) || [];
    const sec = sections.find(s => String(s.id) === String(secId));
    if (!sec) {
      if (el.sectionInspectorTag) el.sectionInspectorTag.textContent = '—';
      el.sectionInspectorBody.textContent = 'Секция не найдена в текущем варианте.';
      return;
    }
    if (el.sectionInspectorTag) el.sectionInspectorTag.textContent = sec.label || sec.id;
    const ap = sec.apartments || {};
    el.sectionInspectorBody.innerHTML = `
      <table class="passport-table">
        <tbody>
          <tr><td>Корпус</td><td><b>${escapeHtml(sec.building_name || sec.building_id || '—')}</b></td></tr>
          <tr><td>Тип секции</td><td>${escapeHtml(sec.type_name || sec.type_id || '—')} (${escapeHtml(sec.category_label || '')})</td></tr>
          <tr><td>Этажность / Высота</td><td>${sec.floors} эт. (${sec.height_m} м)</td></tr>
          <tr><td>Габариты</td><td>${sec.width} × ${sec.depth} м (${sec.footprint_area} м²)</td></tr>
          <tr><td>GFA секции</td><td>${fmtNum(sec.gfa)} м²</td></tr>
          <tr><td>Квартир</td><td>${fmtInt(sec.apartments_total)} шт. (Ст:${ap.studio || 0} / 1к:${ap['1k'] || 0} / 2к:${ap['2k'] || 0} / 3к:${ap['3k'] || 0} / 4к:${ap['4k'] || 0})</td></tr>
        </tbody>
      </table>
    `;
  }

  // --- 3D VIEWER SYNC & INSOLATION TOGGLE ---
  function sync3dViewer(specificData = null) {
    if (!el.iframe3d || !el.iframe3d.contentWindow) return;
    const v3dData = specificData ||
      (state.currentScenario && state.currentScenario.viewer_3d_data) ||
      (state.currentData && state.currentData.viewer_3d_data);
    if (!v3dData) return;

    try {
      el.iframe3d.contentWindow.postMessage({ type: 'SET_THEME', theme: getActiveTheme() }, '*');
      el.iframe3d.contentWindow.postMessage({ type: 'activate' }, '*');
      el.iframe3d.contentWindow.postMessage({ type: 'loadData', data: v3dData, basemap: 'osm' }, '*');
    } catch (_) {}
  }

  function updateInsolationButtonUI() {
    if (el.btnToggleProjInsol) {
      el.btnToggleProjInsol.classList.toggle('active', state.isProjectInsolActive);
    }
    if (el.btnToggleSurrInsol) {
      el.btnToggleSurrInsol.classList.toggle('active', state.isSurrInsolActive);
    }
  }

  function sendInsolationTo3d() {
    if (state.activeView !== '3d') setCanvasView('3d');
    const send = () => {
      try {
        if (el.iframe3d && el.iframe3d.contentWindow) {
          el.iframe3d.contentWindow.postMessage({
            type: 'toggleInsolation',
            showProject: state.isProjectInsolActive,
            showSurroundings: state.isSurrInsolActive
          }, '*');
        }
      } catch (_) {}
    };
    send();
    setTimeout(send, 80);
  }

  const SECTION_TYPE_LABELS = {
    MIDDLE: 'Рядовая',
    END: 'Торцевая',
    CORNER: 'Угловая',
    TOWER: 'Башня',
    UNIVERSAL: 'Универсальная'
  };

  function closeSectionsLibraryModal() {
    if (el.modalSectionsTable) el.modalSectionsTable.style.display = 'none';
  }

  function openBimViewerModal(floors) {
    const modal = document.getElementById('modal-bim-viewer');
    const iframe = document.getElementById('bim-viewer-iframe');
    if (!modal || !iframe) return;
    const f = Number(floors);
    const targetUrl = Number.isFinite(f) && f >= 2 ? `/bim-viewer/?floors=${encodeURIComponent(f)}` : '/bim-viewer/';
    if (iframe.getAttribute('src') !== targetUrl) {
      iframe.setAttribute('src', targetUrl);
    }
    modal.style.display = 'flex';
  }

  function closeBimViewerModal() {
    const modal = document.getElementById('modal-bim-viewer');
    const iframe = document.getElementById('bim-viewer-iframe');
    if (modal) modal.style.display = 'none';
    if (iframe) iframe.setAttribute('src', 'about:blank');
  }

  async function openSectionsLibraryModal() {
    if (!el.modalSectionsTable) return;
    el.modalSectionsTable.style.display = 'flex';
    if (el.tbodySectionsLibrary) {
      el.tbodySectionsLibrary.innerHTML = '<tr><td colspan="7" style="text-align:center; padding:20px; color:var(--text-muted);">Загрузка каталога...</td></tr>';
    }
    try {
      const res = await fetch('/api/library');
      const data = await res.json().catch(() => ({}));
      if (!res.ok || !Array.isArray(data.catalog)) {
        throw new Error(data.error || `HTTP ${res.status}`);
      }
      const rows = data.catalog;
      if (el.modalSectionsCount) el.modalSectionsCount.textContent = `${rows.length} секций`;
      if (el.tbodySectionsLibrary) {
        if (rows.length === 0) {
          el.tbodySectionsLibrary.innerHTML = '<tr><td colspan="7" style="text-align:center; padding:20px; color:var(--text-muted);">Каталог пуст</td></tr>';
          return;
        }
        el.tbodySectionsLibrary.innerHTML = rows.map(s => {
          const mark = escapeHtml(s.code || s.id || s.name || '—');
          const cat = String(s.category || '').toUpperCase();
          const typeLabel = escapeHtml(SECTION_TYPE_LABELS[cat] || s.category || '—');
          const dims = `${fmtNum(s.width)} × ${fmtNum(s.depth)}`;
          const floors = `${s.min_floors ?? '—'}–${s.max_floors ?? '—'}`;
          const area = fmtNum(s.floor_area);
          const apts = s.total_apartments_per_floor != null ? fmtInt(s.total_apartments_per_floor) : '—';
          const ground = s.has_commercial_ground ? 'Коммерция' : 'Жилой';
          const rawCode = String(s.code || s.id || s.name || '');
          const isSh1 = (s.has_bim != null) ? !!s.has_bim : /^Ш1(\b|[-_.\s]|$)/i.test(rawCode.trim());
          const bimCell = isSh1
            ? '<td><button type="button" class="angle-btn btn-open-bim-lib" style="padding:4px 8px; font-size:11.5px; font-weight:600; white-space:nowrap;">Ознакомиться с BIM-моделью</button></td>'
            : '<td style="color:var(--text-muted);">—</td>';
          return `
            <tr>
              <td style="font-weight:700;">${mark}</td>
              <td>${typeLabel}</td>
              <td class="num">${dims}</td>
              <td class="num">${floors}</td>
              <td class="num">${area}</td>
              <td class="num">${apts}</td>
              <td>${ground}</td>
              ${bimCell}
            </tr>
          `;
        }).join('');
        el.tbodySectionsLibrary.querySelectorAll('.btn-open-bim-lib').forEach(btn => {
          btn.addEventListener('click', openBimViewerModal);
        });
      }
    } catch (err) {
      if (el.tbodySectionsLibrary) {
        el.tbodySectionsLibrary.innerHTML = `<tr><td colspan="7" style="text-align:center; padding:20px; color:var(--danger);">Ошибка загрузки: ${escapeHtml(err.message)}</td></tr>`;
      }
    }
  }

  function updateSurroundingOverridesBadge() {
    const count = Object.keys(state.surrounding_height_overrides || {}).length;
    if (el.surrOverridesCountText) {
      el.surrOverridesCountText.textContent = `Правок высоты окружения: ${count}`;
    }
    if (el.btnResetSurrOverrides) {
      el.btnResetSurrOverrides.style.display = count > 0 ? 'inline-block' : 'none';
    }
  }

  // --- CANVAS VIEW & LAYERS ---
  function setCanvasView(viewKey) {
    const resolved = (viewKey === '3d') ? '3d' : 'svg';
    state.activeView = resolved;
    if (el.tabCanvasSvg) el.tabCanvasSvg.classList.toggle('active', resolved === 'svg');
    if (el.tabCanvas3d) el.tabCanvas3d.classList.toggle('active', resolved === '3d');

    if (el.canvasPanes.svg) el.canvasPanes.svg.classList.toggle('active', resolved === 'svg');
    if (el.canvasPanes.view3d) el.canvasPanes.view3d.classList.toggle('active', resolved === '3d');

    if (el.cadZoomControls) el.cadZoomControls.style.display = (resolved === 'svg') ? 'flex' : 'none';
    if (el.canvasBasemapBar) el.canvasBasemapBar.style.display = (resolved === '3d') ? 'none' : 'flex';
    if (el.canvasLayersBar) {
      el.canvasLayersBar.style.display = (resolved === '3d' || state.currentStep === 1) ? 'none' : 'flex';
    }

    if (resolved === 'svg' && state.currentData) {
      fitSvgToViewport(state.currentData.svg_viewbox || '0 0 1000 700');
    } else if (resolved === '3d') {
      hideSvgBuildingPopover();
      sync3dViewer();
    }
  }

  function applyLayerVisibility() {
    const showRoad = state.layerVisibility.road !== false;
    if (el.svgRoadCorridorLayer) el.svgRoadCorridorLayer.style.display = showRoad ? '' : 'none';
    if (el.svgRoadBufferLayer) el.svgRoadBufferLayer.style.display = showRoad ? '' : 'none';
    if (el.svgRoadCenterlinesLayer) el.svgRoadCenterlinesLayer.style.display = showRoad ? '' : 'none';
    if (el.svgSubBlocksLayer) el.svgSubBlocksLayer.style.display = showRoad ? '' : 'none';
    if (el.svgFireSafetyLayer) el.svgFireSafetyLayer.style.display = state.layerVisibility.fire ? '' : 'none';
  }

  // --- EVENT BINDINGS ---
  function bindEvents() {
    // Stepper
    if (el.stepperStep1) el.stepperStep1.addEventListener('click', () => setStep(1));
    if (el.stepperStep2) el.stepperStep2.addEventListener('click', () => setStep(2));
    if (el.stepperStep3) el.stepperStep3.addEventListener('click', () => setStep(3));

    // Step 1 Mode Switcher (2 modes)
    el.modeBtns.forEach(btn => {
      btn.addEventListener('click', () => {
        const mode = btn.dataset.mode;
        state.mode = mode;
        clearStep1Error();
        el.modeBtns.forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
        Object.keys(el.panes).forEach(k => {
          if (el.panes[k]) el.panes[k].classList.toggle('active', k === mode);
        });
      });
    });

    // Step 1: PKK Lookup
    async function triggerPkkLookup() {
      const cadNum = el.inputCadNum ? el.inputCadNum.value.trim() : '';
      if (!cadNum) {
        if (el.inputCadNum) el.inputCadNum.focus();
        return;
      }
      clearStep1Error();
      resetPipelineForNewSite();
      state.cad_query = cadNum;
      state.userHasMovedSite = false;
      state.override_lat = 0.0;
      state.override_lon = 0.0;
      if (el.btnFetchPkk) { el.btnFetchPkk.disabled = true; el.btnFetchPkk.textContent = '...'; }
      try {
        const res = await fetch('/api/pkk-lookup', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ cadastral_number: cadNum })
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok || data.success === false || data.error) {
          const msg = data.error || 'Участок не найден на ПКК Росреестра';
          if (el.pkkBadge) {
            el.pkkBadge.style.display = 'block';
            el.pkkBadge.style.color = 'var(--danger)';
            el.pkkBadge.textContent = msg;
          }
          showStep1Error(msg);
          return;
        }
        if (el.pkkBadge) {
          el.pkkBadge.style.display = 'block';
          el.pkkBadge.style.color = 'var(--success)';
          el.pkkBadge.textContent = 'Границы получены из ПКК';
        }
        await apiPreviewSite(true);
      } catch (err) {
        showStep1Error('Ошибка соединения при запросе ПКК');
      } finally {
        if (el.btnFetchPkk) { el.btnFetchPkk.disabled = false; el.btnFetchPkk.textContent = 'Найти'; }
      }
    }

    if (el.btnFetchPkk) el.btnFetchPkk.addEventListener('click', triggerPkkLookup);
    if (el.inputCadNum) {
      el.inputCadNum.addEventListener('keydown', e => {
        if (e.key === 'Enter') { e.preventDefault(); triggerPkkLookup(); }
      });
    }

    // Step 1: Geographic Coordinates (lat, lon)
    if (el.btnApplyCoords) {
      el.btnApplyCoords.addEventListener('click', () => {
        const raw = el.textareaCoords ? el.textareaCoords.value.trim() : '';
        if (!raw) {
          showStep1Error('Введите координаты (широта, долгота) в текстовое поле.');
          return;
        }
        clearStep1Error();
        resetPipelineForNewSite();
        state.mode = 'points';
        state.gpzu_coordinates = raw;
        state.userHasMovedSite = false;
        state.override_lat = 0.0;
        state.override_lon = 0.0;
        apiPreviewSite(true);
      });
    }

    // Step 1: Lock Site
    if (el.btnLockSite) {
      el.btnLockSite.addEventListener('click', () => {
        if (!state.currentData) return;
        state.isLocked = true;
        setStep(2);
        apiPreviewSite(true);
      });
    }

    // Step 2: Road width, BSP seed, Min block area, Free draw
    if (el.sliderRoadWidth) {
      el.sliderRoadWidth.addEventListener('input', () => {
        state.road_width = parseFloat(el.sliderRoadWidth.value);
        if (el.valRoadWidth) el.valRoadWidth.textContent = `${state.road_width.toFixed(1)} м`;
      });
      el.sliderRoadWidth.addEventListener('change', () => apiPreviewSite(true));
    }
    function parseHaToSqm(raw) {
      const normalized = String(raw || '').trim().replace(',', '.');
      let ha = parseFloat(normalized);
      if (isNaN(ha) || ha < 0.1) ha = 1.5;
      ha = Math.round(ha * 100) / 100;
      return { ha, sqm: Math.round(ha * 10000) };
    }

    if (el.inputMinBlockArea) {
      el.inputMinBlockArea.addEventListener('change', () => {
        const parsed = parseHaToSqm(el.inputMinBlockArea.value);
        el.inputMinBlockArea.value = String(parsed.ha);
        state.min_block_area = parsed.sqm;
        apiPreviewSite(true);
      });
    }
    if (el.btnBspNext) {
      el.btnBspNext.addEventListener('click', () => {
        state.frozen_auto_roads = [];
        state.block_seed += 1;
        if (el.valBlockSeed) el.valBlockSeed.textContent = `Вариант #${state.block_seed}`;
        state.currentScenario = null;
        apiPreviewSite(true);
      });
    }
    if (el.btnBspReset) {
      el.btnBspReset.addEventListener('click', () => {
        state.frozen_auto_roads = [];
        state.block_seed = 0;
        if (el.valBlockSeed) el.valBlockSeed.textContent = 'Вариант #0';
        state.currentScenario = null;
        apiPreviewSite(true);
      });
    }
    if (el.btnDrawRoad) {
      el.btnDrawRoad.addEventListener('click', () => toggleDrawingMode(!state.isDrawingRoad));
    }
    if (el.btnFinishCurrentRoad) {
      el.btnFinishCurrentRoad.addEventListener('click', finishCurrentRoad);
    }
    if (el.btnClearRoads) {
      el.btnClearRoads.addEventListener('click', () => {
        state.custom_roads = [];
        state.frozen_auto_roads = [];
        state.block_seed = 0;
        if (el.valBlockSeed) el.valBlockSeed.textContent = 'Вариант #0';
        state.currentScenario = null;
        updateCustomRoadsUI();
        apiPreviewSite(true);
      });
    }
    if (el.btnStep2Back) el.btnStep2Back.addEventListener('click', () => setStep(1));

    // Generation Parameters (on Step 2) & Step 3 Actions
    if (el.sliderStep3Height) {
      el.sliderStep3Height.addEventListener('input', () => {
        state.max_building_height_m = parseInt(el.sliderStep3Height.value, 10);
        if (el.valStep3Height) el.valStep3Height.textContent = `${state.max_building_height_m} м`;
      });
    }
    if (el.inputBuildingGap) {
      const syncGap = (clampAndFormat) => {
        let val = parseInt(el.inputBuildingGap.value, 10);
        if (isNaN(val)) {
          if (!clampAndFormat) return;
          val = 18;
        }
        val = Math.max(6, Math.min(50, val));
        state.building_gap = val;
        if (clampAndFormat) el.inputBuildingGap.value = String(val);
      };
      el.inputBuildingGap.addEventListener('input', () => syncGap(false));
      el.inputBuildingGap.addEventListener('change', () => syncGap(true));
    }
    if (el.sliderStep3MaxSections) {
      el.sliderStep3MaxSections.addEventListener('input', () => {
        state.max_sections = parseInt(el.sliderStep3MaxSections.value, 10);
        if (el.labelStep3MaxSections) el.labelStep3MaxSections.textContent = `${state.max_sections} секций`;
      });
    }
    if (el.sliderStep3Bcr) {
      el.sliderStep3Bcr.addEventListener('input', () => {
        state.max_bcr = parseInt(el.sliderStep3Bcr.value, 10);
        if (el.valStep3Bcr) el.valStep3Bcr.textContent = `${state.max_bcr}%`;
      });
    }
    if (el.btnGenerateLayout) el.btnGenerateLayout.addEventListener('click', apiGenerateLayout);
    if (el.btnRecalcStep3) el.btnRecalcStep3.addEventListener('click', apiGenerateLayout);
    if (el.btnStep3Back) el.btnStep3Back.addEventListener('click', () => setStep(2));

    if (el.btnToggleProjInsol) {
      el.btnToggleProjInsol.addEventListener('click', () => {
        state.isProjectInsolActive = !state.isProjectInsolActive;
        updateInsolationButtonUI();
        sendInsolationTo3d();
      });
    }
    if (el.btnToggleSurrInsol) {
      el.btnToggleSurrInsol.addEventListener('click', () => {
        state.isSurrInsolActive = !state.isSurrInsolActive;
        updateInsolationButtonUI();
        sendInsolationTo3d();
      });
    }

    // Section Library Modal
    if (el.btnHeaderSections) {
      el.btnHeaderSections.addEventListener('click', openSectionsLibraryModal);
    }
    if (el.btnCloseSectionsModal) {
      el.btnCloseSectionsModal.addEventListener('click', closeSectionsLibraryModal);
    }
    if (el.btnCloseSectionsModalFooter) {
      el.btnCloseSectionsModalFooter.addEventListener('click', closeSectionsLibraryModal);
    }
    if (el.modalSectionsTable) {
      el.modalSectionsTable.addEventListener('click', e => {
        if (e.target === el.modalSectionsTable) closeSectionsLibraryModal();
      });
    }

    const btnCloseBimModal = document.getElementById('btn-close-bim-modal');
    if (btnCloseBimModal) {
      btnCloseBimModal.addEventListener('click', closeBimViewerModal);
    }
    const modalBimViewer = document.getElementById('modal-bim-viewer');
    if (modalBimViewer) {
      modalBimViewer.addEventListener('click', e => {
        if (e.target === modalBimViewer) closeBimViewerModal();
      });
    }

    if (el.btnResetSurrOverrides) {
      el.btnResetSurrOverrides.addEventListener('click', () => {
        state.surrounding_height_overrides = {};
        updateSurroundingOverridesBadge();
        apiGenerateLayout();
      });
    }

    if (el.btnFloatingRecalc) {
      el.btnFloatingRecalc.addEventListener('click', () => {
        if (el.floatingRecalcWrap) el.floatingRecalcWrap.style.display = 'none';
        apiGenerateLayout();
      });
    }

    function triggerDownload(url, filename) {
      const a = document.createElement('a');
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
    }
    if (el.btnExport3d) el.btnExport3d.addEventListener('click', () => triggerDownload('/api/export/3d-html', 'plan_3d.html'));
    if (el.btnExportReport) el.btnExportReport.addEventListener('click', () => triggerDownload('/api/export/report', 'tep_report.txt'));
    if (el.btnExportReportHtml) {
      el.btnExportReportHtml.addEventListener('click', () => {
        const active = Array.isArray(state.currentScenarios) ? state.currentScenarios[state.activeVariantIndex] : null;
        const vid = active && active.variant_id ? `?variant_id=${encodeURIComponent(active.variant_id)}` : '';
        window.open(`/api/export/report_html${vid}`, '_blank');
      });
    }

    // Canvas tabs & basemap & layers
    if (el.tabCanvasSvg) el.tabCanvasSvg.addEventListener('click', () => setCanvasView('svg'));
    if (el.tabCanvas3d) el.tabCanvas3d.addEventListener('click', () => setCanvasView('3d'));

    el.basemapBtns.forEach(btn => {
      btn.addEventListener('click', () => {
        state.activeBasemap = btn.dataset.basemap;
        el.basemapBtns.forEach(b => b.classList.toggle('active', b === btn));
        updateSvgBasemap();
      });
    });
    if (el.sliderBasemapOpacity) {
      el.sliderBasemapOpacity.addEventListener('input', () => {
        const val = parseInt(el.sliderBasemapOpacity.value, 10);
        state.basemapOpacity = val / 100.0;
        if (el.labelBasemapOpacity) el.labelBasemapOpacity.textContent = `${val}%`;
        updateSvgBasemap();
      });
    }
    if (el.btnToggleRoad) {
      el.btnToggleRoad.addEventListener('click', () => {
        state.layerVisibility.road = !state.layerVisibility.road;
        el.btnToggleRoad.classList.toggle('active', state.layerVisibility.road);
        applyLayerVisibility();
      });
    }
    if (el.btnToggleFire) {
      el.btnToggleFire.addEventListener('click', () => {
        state.layerVisibility.fire = !state.layerVisibility.fire;
        el.btnToggleFire.classList.toggle('active', state.layerVisibility.fire);
        applyLayerVisibility();
      });
    }

    // SVG Pan, Zoom & Drawing
    if (el.svgCanvas) {
      el.svgCanvas.addEventListener('wheel', e => {
        e.preventDefault();
        const rect = el.svgCanvas.getBoundingClientRect();
        const mx = e.clientX - rect.left;
        const my = e.clientY - rect.top;
        const factor = e.deltaY < 0 ? 1.15 : 0.87;
        const nextScale = Math.max(0.15, Math.min(20, svgScale * factor));
        svgTx = mx - (mx - svgTx) * (nextScale / svgScale);
        svgTy = my - (my - svgTy) * (nextScale / svgScale);
        svgScale = nextScale;
        applySvgTransform();
      }, { passive: false });

      el.svgCanvas.addEventListener('mousedown', e => {
        if (el.svgBuildingPopover && !el.svgBuildingPopover.contains(e.target)) {
          hideSvgBuildingPopover();
        }
        if (state.isDrawingRoad && e.button === 0) {
          const rect = el.svgCanvas.getBoundingClientRect();
          const sx = (e.clientX - rect.left - svgTx) / svgScale;
          const sy = (e.clientY - rect.top - svgTy) / svgScale;
          const { svgToSite } = getCoordHelpers();
          const pt = svgToSite(sx, sy);
          const pts = state.drawingRoadPoints;
          if (pts.length > 0) {
            const prev = pts[pts.length - 1];
            if (Math.hypot(pt[0] - prev[0], pt[1] - prev[1]) < 3.0) {
              return;
            }
          }
          pts.push(pt);
          renderDrawingPreview(sx, sy);
          return;
        }
        if (e.button === 0 && !state.activeHandleDrag) {
          isPanningSvg = true;
          panStartX = e.clientX - svgTx;
          panStartY = e.clientY - svgTy;
        }
      });

      el.svgCanvas.addEventListener('contextmenu', e => {
        if (state.isDrawingRoad) {
          e.preventDefault();
          finishCurrentRoad();
        }
      });

      window.addEventListener('mousemove', e => {
        if (state.activeHandleDrag && el.svgCanvas) {
          const rect = el.svgCanvas.getBoundingClientRect();
          const sx = (e.clientX - rect.left - svgTx) / svgScale;
          const sy = (e.clientY - rect.top - svgTy) / svgScale;
          const { svgToSite } = getCoordHelpers();
          const { roadIdx, ptIdx } = state.activeHandleDrag;
          if (state.custom_roads[roadIdx] && state.custom_roads[roadIdx].points[ptIdx]) {
            state.custom_roads[roadIdx].points[ptIdx] = svgToSite(sx, sy);
            renderOptimisticRoads();
            renderCustomRoadHandles();
          }
          return;
        }
        if (state.isDrawingRoad && state.drawingRoadPoints.length > 0 && el.svgCanvas) {
          const rect = el.svgCanvas.getBoundingClientRect();
          const sx = (e.clientX - rect.left - svgTx) / svgScale;
          const sy = (e.clientY - rect.top - svgTy) / svgScale;
          renderDrawingPreview(sx, sy);
          return;
        }
        if (isPanningSvg) {
          svgTx = e.clientX - panStartX;
          svgTy = e.clientY - panStartY;
          applySvgTransform();
        }
      });

      window.addEventListener('mouseup', () => {
        if (state.activeHandleDrag) {
          state.activeHandleDrag = null;
          state.block_seed = 0;
          if (el.valBlockSeed) el.valBlockSeed.textContent = 'Вариант #0';
          updateCustomRoadsUI();
          apiPreviewSite(true);
        }
        isPanningSvg = false;
      });
    }

    window.addEventListener('keydown', e => {
      if (state.isDrawingRoad && e.key === 'Enter') {
        e.preventDefault();
        finishCurrentRoad();
      } else if (state.isDrawingRoad && e.key === 'Escape') {
        toggleDrawingMode(false);
      } else if (e.key === 'Escape') {
        hideSvgBuildingPopover();
        const bimModal = document.getElementById('modal-bim-viewer');
        if (bimModal && bimModal.style.display === 'flex') {
          closeBimViewerModal();
        } else if (el.modalSectionsTable && el.modalSectionsTable.style.display === 'flex') {
          closeSectionsLibraryModal();
        }
      }
    });

    if (el.btnZoomIn) el.btnZoomIn.addEventListener('click', () => { svgScale *= 1.25; applySvgTransform(); });
    if (el.btnZoomOut) el.btnZoomOut.addEventListener('click', () => { svgScale *= 0.8; applySvgTransform(); });
    if (el.btnZoomReset) el.btnZoomReset.addEventListener('click', () => {
      if (state.currentData) fitSvgToViewport(state.currentData.svg_viewbox || '0 0 1000 700');
    });

    // PostMessage listener (Leaflet & 3D Viewer)
    window.addEventListener('message', e => {
      if (!e.data) return;
      if (e.data.type === 'viewer3dReady') {
        sendThemeTo3d(getActiveTheme());
        sync3dViewer();
      } else if (e.data.type === 'section_click' && e.data.section_id) {
        renderSectionInspector(e.data.section_id);
      } else if (e.data.type === 'open_bim_viewer') {
        openBimViewerModal(e.data.floors);
      } else if (e.data.type === 'insolationToggled') {
        if (typeof e.data.showProject === 'boolean') {
          state.isProjectInsolActive = e.data.showProject;
        }
        if (typeof e.data.showSurroundings === 'boolean') {
          state.isSurrInsolActive = e.data.showSurroundings;
        }
        updateInsolationButtonUI();
      } else if (e.data.type === 'surrounding_height_override') {
        const bId = e.data.id;
        const newH = parseFloat(e.data.height);
        if (bId && !isNaN(newH)) {
          state.surrounding_height_overrides[bId] = newH;
          updateSurroundingOverridesBadge();
          if (el.floatingRecalcWrap) el.floatingRecalcWrap.style.display = 'block';
        }
      } else if (e.data.type === 'siteMoved') {
        state.userHasMovedSite = true;
        state.override_lat = e.data.lat;
        state.override_lon = e.data.lon;
        apiPreviewSite();
      }
    });
  }

  // --- THEME (BIMPRO LIGHT / DARK) ---
  function getActiveTheme() {
    try {
      const saved = localStorage.getItem('bimprompt-theme');
      if (saved === 'dark' || saved === 'light') return saved;
    } catch (_) {}
    return document.documentElement.getAttribute('data-theme') === 'dark' ? 'dark' : 'light';
  }

  function sendThemeTo3d(theme) {
    if (el.iframe3d && el.iframe3d.contentWindow) {
      try {
        el.iframe3d.contentWindow.postMessage({ type: 'SET_THEME', theme }, '*');
      } catch (_) {}
    }
  }

  function applyTheme(theme) {
    const t = (theme === 'dark') ? 'dark' : 'light';
    document.documentElement.setAttribute('data-theme', t);
    if (t === 'dark') {
      document.body.classList.remove('light-theme', 'light');
      document.body.classList.add('dark-theme', 'dark');
    } else {
      document.body.classList.remove('dark-theme', 'dark');
      document.body.classList.add('light-theme', 'light');
    }
    try { localStorage.setItem('bimprompt-theme', t); } catch (_) {}
    sendThemeTo3d(t);
  }

  // --- INIT ---
  applyTheme(getActiveTheme());
  const btnThemeToggle = document.getElementById('btn-theme-toggle');
  if (btnThemeToggle) {
    btnThemeToggle.addEventListener('click', () => {
      applyTheme(getActiveTheme() === 'dark' ? 'light' : 'dark');
    });
  }
  if (el.iframe3d) {
    el.iframe3d.addEventListener('load', () => sendThemeTo3d(getActiveTheme()));
  }
  initEmptyState();
  setCanvasView('svg');
  bindEvents();
})();
