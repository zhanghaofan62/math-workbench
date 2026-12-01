(function () {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const state = {students: [], selectedStudent: null, studentSelectionRequest: 0, resourceSnapshot: null, config: null, revision: 0, publishedGachaVersion: 0, loading: false};
  const labels = {
    combat: {
      basePower: '角色基础战力', checkInPowerCap: '每日打卡攻击上限', maxLives: '副本初始生命',
      damageCaps: {basic: '初阶单次伤害上限', medium: '中阶单次伤害上限', advanced: '高阶单次伤害上限'},
    },
    resources: {
      drawCost: '单抽钻石', tenDrawCost: '十连钻石', armorFragmentForgeCost: '高级防具制作碎片',
      clearRewardCoins: {basic: '初阶通关金币', medium: '中阶通关金币', advanced: '高阶通关金币'},
    },
  };

  function localToken() {
    const cookie = document.cookie.match(/(?:^|;\s*)local_token=([^;]+)/)?.[1] || '';
    return decodeURIComponent(cookie) || localStorage.getItem('local_token') || '';
  }

  async function request(url, options) {
    const response = await fetch(url, Object.assign({}, options || {}, {
      headers: Object.assign({'X-Local-Token': localToken()}, (options || {}).headers || {}),
      cache: 'no-store',
    }));
    let data = {};
    try { data = await response.json(); } catch (_) {}
    if (!response.ok) {
      const detail = data.detail && typeof data.detail === 'object' ? data.detail : data;
      const error = new Error(detail.message || (typeof data.detail === 'string' ? data.detail : '') || '请求失败');
      error.status = response.status;
      throw error;
    }
    return data;
  }

  function setPath(target, path, value) {
    const parts = path.split('.');
    let cursor = target;
    parts.slice(0, -1).forEach((part) => { cursor = cursor[part]; });
    cursor[parts[parts.length - 1]] = value;
  }

  function numberField(label, path, value, options) {
    const settings = options || {};
    const wrapper = document.createElement('label');
    wrapper.className = 'resource-field rounded-xl border border-violet-100 bg-white/70 p-3';
    const caption = document.createElement('span');
    caption.textContent = label;
    const input = document.createElement('input');
    input.type = 'number'; input.value = String(value ?? 0);
    input.min = String(settings.min ?? 0); input.max = String(settings.max ?? 1000000);
    input.step = String(settings.step ?? 1); input.dataset.configPath = path;
    wrapper.append(caption, input);
    return wrapper;
  }

  function tableCell(text) {
    const cell = document.createElement('td');
    cell.textContent = String(text ?? '');
    return cell;
  }

  function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>"']/g, (character) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[character]));
  }

  function resourceCorrectionPendingKey(studentId) {
    return `gameResourceCorrectionPending:${Number(studentId)}`;
  }

  function assetLine(label, value) {
    const item = document.createElement('li');
    item.className = 'flex flex-wrap items-center justify-between gap-x-3 gap-y-1 border-b border-amber-100 py-1.5 last:border-0';
    const name = document.createElement('span'); name.className = 'min-w-0 text-[11px] text-slate-700'; name.textContent = label;
    const detail = document.createElement('span'); detail.className = 'shrink-0 text-[10px] text-slate-500'; detail.textContent = value;
    item.append(name, detail); return item;
  }

  function renderOwnedAssetGroup(host, title, entries, format, idKey) {
    const section = document.createElement('section');
    const heading = document.createElement('h4'); heading.className = 'text-[11px] font-bold text-amber-950'; heading.textContent = title;
    const list = document.createElement('ul'); list.className = 'mt-1';
    if (entries.length) entries.forEach((entry) => list.append(assetLine(entry.name || entry[idKey] || '未命名', format(entry))));
    else list.append(assetLine('暂无', ''));
    section.append(heading, list); host.append(section);
  }

  function renderStudentGameResources(snapshot) {
    const panel = $('resourceStudentAssetsPanel');
    const resourceGrid = $('resourceStudentResourceGrid');
    const assetsHost = $('resourceStudentOwnedAssets');
    const target = $('resourceStudentCorrectionTarget');
    if (!panel || !resourceGrid || !assetsHost || !target) return;

    state.resourceSnapshot = snapshot;
    panel.classList.remove('hidden');
    $('resourceStudentAssetStatus').textContent = '云端账户已读取。';
    $('resourceStudentAssetRevision').textContent = snapshot?.revision ? `账户版本 ${snapshot.revision}` : '';

    const catalog = Array.isArray(snapshot?.catalog) ? snapshot.catalog
      : (Array.isArray(snapshot?.items) ? snapshot.items : []);
    resourceGrid.replaceChildren();
    if (catalog.length) {
      catalog.forEach((item) => {
        const card = document.createElement('div');
        card.className = 'flex items-center justify-between gap-3 rounded-lg border border-amber-200/70 bg-white/75 px-3 py-2';
        const name = document.createElement('span'); name.className = 'text-[11px] text-amber-900/80'; name.textContent = item.label || item.target || '未命名资源';
        const amount = document.createElement('strong'); amount.className = 'text-xs text-amber-950';
        amount.textContent = `${Number(item.value || 0).toLocaleString('zh-CN')} ${item.unit || ''}`.trim();
        card.append(name, amount); resourceGrid.append(card);
      });
    } else {
      const empty = document.createElement('p'); empty.className = 'text-[11px] text-amber-800/70'; empty.textContent = '暂无资源记录'; resourceGrid.append(empty);
    }

    const assets = snapshot?.assets || {};
    const equipment = Array.isArray(assets.equipment) ? assets.equipment : [];
    const pets = Array.isArray(assets.pets) ? assets.pets : [];
    const inventory = Array.isArray(assets.items) ? assets.items : [];
    const chests = Array.isArray(assets.chests) ? assets.chests : [];
    const equipmentState = (item) => {
      const equipped = item.equipped ? '已装备' : '持有';
      if (item.durability != null && item.maxDurability != null) return `${equipped} · 耐久 ${item.durability}/${item.maxDurability}`;
      return Number(item.level) > 0 ? `${equipped} · ${Number(item.level)}级` : equipped;
    };
    const petState = (pet) => `${Number(pet.level) || 0}级 · 饱食度 ${pet.hunger == null ? '--' : Number(pet.hunger)}/100${pet.equipped ? ' · 出战' : ''}`;
    const chestStates = {locked: '待开启', warning: '等待再次尝试', opened: '已开启', destroyed: '已损坏'};
    const difficulties = {basic: '初阶', medium: '中阶', advanced: '高阶'};
    const chestState = (chest) => `${chest.dungeonName || chest.dungeonId || ''}${chest.difficulty ? ` · ${difficulties[chest.difficulty] || chest.difficulty}` : ''} · ${chestStates[chest.status] || chest.status || '状态未知'}`;
    assetsHost.replaceChildren();
    renderOwnedAssetGroup(assetsHost, '装备', equipment, equipmentState, 'assetId');
    renderOwnedAssetGroup(assetsHost, '宠物', pets, petState, 'assetId');
    renderOwnedAssetGroup(assetsHost, '其他道具', inventory, (item) => item.equipped ? '已装备' : '持有', 'assetId');
    renderOwnedAssetGroup(assetsHost, '宝箱', chests, chestState, 'chestId');

    const editableItems = Array.isArray(snapshot?.editableItems) ? snapshot.editableItems
      : (Array.isArray(snapshot?.items) ? snapshot.items.filter((item) => item.editable !== false) : []);
    const previous = target.value;
    target.replaceChildren(new Option('请选择资源', ''));
    editableItems.forEach((item) => target.add(new Option(item.label || item.target, item.target)));
    if (editableItems.some((item) => item.target === previous)) target.value = previous;
    $('resourceStudentCorrectionSubmit').disabled = !editableItems.length;
    if (!editableItems.length) $('resourceStudentCorrectionStatus').textContent = '当前没有可调整的资源。';
  }

  async function loadStudentGameResources(student, selectionRequest) {
    const panel = $('resourceStudentAssetsPanel');
    panel.classList.remove('hidden');
    $('resourceStudentAssetRevision').textContent = '';
    $('resourceStudentAssetStatus').textContent = '正在读取云端账户…';
    $('resourceStudentResourceGrid').replaceChildren();
    $('resourceStudentOwnedAssets').replaceChildren();
    $('resourceStudentCorrectionTarget').replaceChildren(new Option('请选择资源', ''));
    $('resourceStudentCorrectionSubmit').disabled = true;
    $('resourceStudentCorrectionStatus').textContent = '';
    try {
      const snapshot = await request(`/api/students/${encodeURIComponent(student.id)}/game-resources`);
      if (selectionRequest !== state.studentSelectionRequest || Number(state.selectedStudent?.id) !== Number(student.id)) return;
      renderStudentGameResources(snapshot);
    } catch (error) {
      if (selectionRequest !== state.studentSelectionRequest || Number(state.selectedStudent?.id) !== Number(student.id)) return;
      $('resourceStudentAssetStatus').textContent = error.message || '无法读取该学生的云端游戏账户。';
      $('resourceStudentCorrectionSubmit').disabled = true;
    }
  }

  async function submitStudentResourceCorrection(event) {
    event.preventDefault();
    const student = state.selectedStudent;
    const snapshot = state.resourceSnapshot;
    if (!student || !snapshot) return;
    const target = $('resourceStudentCorrectionTarget').value;
    const operation = $('resourceStudentCorrectionOperation').value;
    const value = Number($('resourceStudentCorrectionValue').value);
    const reason = $('resourceStudentCorrectionReason').value.trim();
    if (!target || !Number.isInteger(value) || (operation === 'delta' && value === 0)
        || (operation === 'set' && value < 0) || !reason) {
      $('resourceStudentCorrectionStatus').textContent = '请选择资源，并填写有效数量和调整原因。';
      return;
    }

    const storageKey = resourceCorrectionPendingKey(student.id);
    let pending = null;
    try { pending = JSON.parse(sessionStorage.getItem(storageKey) || 'null'); } catch (_) {}
    if (pending?.body) {
      $('resourceStudentCorrectionTarget').value = pending.body.target;
      $('resourceStudentCorrectionOperation').value = pending.body.operation;
      $('resourceStudentCorrectionValue').value = pending.body.value;
      $('resourceStudentCorrectionReason').value = pending.body.reason;
      $('resourceStudentCorrectionStatus').textContent = '正在用同一请求编号重试上一笔未确认的调整。';
    } else {
      pending = {body: {
        target, operation, value, reason, expectedRevision: Number(snapshot.revision),
        clientRequestId: window.crypto?.randomUUID ? window.crypto.randomUUID() : `teacher-${Date.now()}-${Math.random().toString(36).slice(2)}`,
      }};
      try { sessionStorage.setItem(storageKey, JSON.stringify(pending)); } catch (_) {}
    }

    const button = $('resourceStudentCorrectionSubmit'); button.disabled = true;
    try {
      const result = await request(`/api/students/${encodeURIComponent(student.id)}/game-resources/manual-corrections`, {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(pending.body),
      });
      try { sessionStorage.removeItem(storageKey); } catch (_) {}
      renderStudentGameResources(result.snapshot);
      $('resourceStudentCorrectionValue').value = '';
      $('resourceStudentCorrectionReason').value = '';
      $('resourceStudentCorrectionStatus').textContent = result.idempotent ? '云端已确认这笔调整。' : '云端已确认，资源流水已记录。';
    } catch (error) {
      if (error.data?.snapshot) renderStudentGameResources(error.data.snapshot);
      if (error.status >= 400 && error.status < 500) {
        try { sessionStorage.removeItem(storageKey); } catch (_) {}
      }
      $('resourceStudentCorrectionStatus').textContent = `${error.message}${error.status >= 500 ? '；再次点击将使用同一请求编号重试。' : ''}`;
    } finally {
      button.disabled = !Array.isArray(state.resourceSnapshot?.editableItems) || !state.resourceSnapshot.editableItems.length;
    }
  }

  function renderRows(table, values, path, {step = 1, min = 0, max = 1000000} = {}) {
    table.replaceChildren();
    Object.entries(values || {}).forEach(([key, value]) => {
      const row = document.createElement('tr');
      const catalogItem = state.config?.catalog?.items?.find((item) => item.itemId === key);
      const fixedNames = {
        'cat-food': '猫粮', cat_food: '猫粮', 'roast-meat': '烤肉', roast_meat: '烤肉',
        salary_card: '工资卡', 'salary-card': '工资卡', mithril_ore: '秘银矿', 'mithril-ore': '秘银矿',
        phantom_fruit: '幻兽果', 'phantom-fruit': '幻兽果', 'fairy-dew': '精灵露', 'undead-residue': '亡灵残渣',
      };
      row.append(tableCell(catalogItem ? `${catalogItem.name}（编号：${key}）` : fixedNames[key] ? `${fixedNames[key]}（编号：${key}）` : `其他商品（编号：${key}）`));
      const cell = document.createElement('td');
      const input = document.createElement('input');
      input.type = 'number'; input.min = String(min); input.max = String(max); input.step = String(step);
      input.value = String(value); input.dataset.configPath = `${path}.${key}`;
      cell.append(input); row.append(cell); table.append(row);
    });
  }

  function renderWeaponPowerItem(item, editable) {
    const details = document.createElement('details'); details.className = 'rounded-xl border border-violet-100 bg-white/80 p-3';
    const summary = document.createElement('summary'); summary.className = 'flex cursor-pointer flex-wrap items-center gap-2 text-xs font-bold text-violet-950';
    const name = document.createElement('span'); name.textContent = item.name || '未命名武器';
    const kind = document.createElement('span'); kind.className = 'rounded-full bg-violet-50 px-2 py-0.5 text-[10px] text-violet-800';
    kind.textContent = item.kind === 'blueprint' ? '蓝图' : '成品';
    const hint = document.createElement('span'); hint.className = 'text-[10px] font-medium text-violet-700'; hint.textContent = '查看详情 ▾';
    summary.append(name, kind, hint); details.append(summary);
    const body = document.createElement('div'); body.className = 'mt-3 space-y-3 border-t border-violet-100 pt-3';
    const weaponId = item.itemId.endsWith('-blueprint') ? item.itemId.slice(0, -'-blueprint'.length) : item.itemId;
    const configured = state.config?.combat?.weaponPower?.[weaponId] || {base: item.powerBonus || 0, perLevel: 0};
    const power = document.createElement('div'); power.className = 'grid gap-2 sm:grid-cols-2';
    power.append(makeFact('各级战力', weaponPowerLevels(item).join(' · ')));
    if (editable) {
      power.append(numberField('基础战力', `combat.weaponPower.${weaponId}.base`, configured.base, {step: 0.01, max: 1000}));
      power.append(numberField('每级增加战力', `combat.weaponPower.${weaponId}.perLevel`, configured.perLevel, {step: 0.01, max: 1000}));
    } else {
      power.append(makeFact('战力设置', '由对应成品武器的战力配置决定'));
    }
    body.append(power, makeFact('资产编号', item.itemId), makeFact('效果说明', weaponEffectText(item)));
    if (item.kind === 'blueprint') body.append(makeFact('制作后武器', item.name.replace(/蓝图$/, '').replace(/-蓝图$/, '') || '对应武器成品'));
    details.append(body); return details;
  }

  function renderBalanceAssetItem(item, category) {
    const details = document.createElement('details'); details.className = 'rounded-xl border border-violet-100 bg-white/80 p-3';
    const summary = document.createElement('summary'); summary.className = 'flex cursor-pointer flex-wrap items-center gap-2 text-xs font-bold text-violet-950';
    const name = document.createElement('span'); name.textContent = item.name || '未命名资产';
    const hint = document.createElement('span'); hint.className = 'text-[10px] font-medium text-violet-700'; hint.textContent = '修改战力 ▾';
    summary.append(name, hint); details.append(summary);
    const body = document.createElement('div'); body.className = 'mt-3 grid gap-2 border-t border-violet-100 pt-3 sm:grid-cols-2 xl:grid-cols-4';
    body.append(makeFact('资产编号', item.itemId), makeFact('稀有度', rarityLabels[item.rarity] || '其他品质'));
    if (category === 'armor') {
      body.append(makeFact('装备位置', armorSlotLabels[item.slot] || item.slot));
      body.append(makeFact('生命值加成', `${item.armorHpBonus ?? '未设置'} 点`));
    } else {
      const race = petRaceLabels[petRacesByAssetId[item.itemId]] || '其他种族';
      body.append(makeFact('宠物种族', race));
    }
    body.append(makeCatalogValueInput(item, 'powerBonus', '基础战力', item.powerBonus ?? 0, {max: 10000, step: 0.01}));
    body.append(makeFact('效果说明', localizeTerms(item.effect || item.description || '暂无效果说明')));
    details.append(body); return details;
  }

  function renderBalanceAssetPower(catalogItems) {
    const host = document.createElement('section'); host.className = 'space-y-3 rounded-xl border border-violet-100 p-3';
    const title = document.createElement('h3'); title.className = 'text-sm font-bold text-violet-950'; title.textContent = '防具与宠物战力';
    const note = document.createElement('p'); note.className = 'text-[11px] text-slate-500';
    note.textContent = '点开分区或资产可查看详情；修改基础战力后，点击下方按钮保存资产目录。'; host.append(title, note);
    const armorItems = catalogItems.filter((item) => item.category === 'armor');
    const armor = makeDisclosure('防具', armorItems.length, 'border-emerald-200 bg-emerald-50/40');
    appendRarityGroups(armor.content, armorItems, (item) => renderBalanceAssetItem(item, 'armor'));
    host.append(armor.details);
    const petItems = catalogItems.filter((item) => item.category === 'pet');
    const pets = makeDisclosure('宠物', petItems.length, 'border-amber-200 bg-amber-50/40');
    const raceOrder = ['dragon', 'human', 'beast', 'slime', 'elf', 'undead'];
    raceOrder.forEach((race) => {
      const rows = petItems.filter((item) => petRacesByAssetId[item.itemId] === race);
      if (!rows.length) return;
      const raceGroup = makeDisclosure(petRaceLabels[race], rows.length, petRaceColors[race]);
      appendRarityGroups(raceGroup.content, rows, (item) => renderBalanceAssetItem(item, 'pet'));
      pets.content.append(raceGroup.details);
    });
    const otherPets = petItems.filter((item) => !petRacesByAssetId[item.itemId]);
    if (otherPets.length) {
      const raceGroup = makeDisclosure('其他种族', otherPets.length, petRaceColors.other);
      appendRarityGroups(raceGroup.content, otherPets, (item) => renderBalanceAssetItem(item, 'pet'));
      pets.content.append(raceGroup.details);
    }
    host.append(pets.details);
    const actions = document.createElement('div'); actions.className = 'flex flex-wrap items-center gap-3 border-t border-violet-100 pt-3';
    const save = document.createElement('button'); save.id = 'saveCatalogPower'; save.type = 'button';
    save.className = 'glass-btn-primary rounded-xl px-4 py-2 text-xs font-bold'; save.textContent = '保存防具与宠物战力';
    const status = document.createElement('span'); status.id = 'catalogPowerSaveStatus'; status.className = 'text-xs text-slate-500'; status.setAttribute('role', 'status'); status.setAttribute('aria-live', 'polite');
    actions.append(save, status); host.append(actions); return host;
  }

  function renderBalanceEditor() {
    const host = $('resourceBalanceEditor');
    host.replaceChildren();
    const config = state.config;
    const topGrid = document.createElement('div');
    topGrid.className = 'grid gap-3 sm:grid-cols-2 xl:grid-cols-4';
    Object.entries(labels.combat).filter(([key]) => key !== 'damageCaps').forEach(([key, label]) => {
      topGrid.append(numberField(label, `combat.${key}`, config.combat[key], {step: key === 'basePower' || key === 'checkInPowerCap' ? 0.01 : 1, max: 1000}));
    });
    Object.entries(labels.combat.damageCaps).forEach(([key, label]) => {
      topGrid.append(numberField(label, `combat.damageCaps.${key}`, config.combat.damageCaps[key], {step: 0.01, max: 100000}));
    });
    topGrid.append(numberField('稀有保底间隔', 'gacha.rarePityInterval', config.gacha.rarePityInterval, {max: 1000}));
    host.append(topGrid);

    const catalogItems = config.catalog?.items || [];
    const weaponItems = catalogItems.filter((item) => item.category === 'weapon');
    const weaponCard = document.createElement('section'); weaponCard.className = 'space-y-3 rounded-xl border border-violet-100 p-3';
    const weaponTitle = document.createElement('h3'); weaponTitle.className = 'text-sm font-bold text-violet-950'; weaponTitle.textContent = '武器战力';
    const weaponNote = document.createElement('p'); weaponNote.className = 'text-[11px] text-slate-500';
    weaponNote.textContent = '武器按蓝图、成品和稀有度分区。点开成品可修改战力；蓝图显示制作后的对应战力。';
    weaponCard.append(weaponTitle, weaponNote);
    [['blueprint', '武器蓝图区'], ['equipment', '实际武器区']].forEach(([kind, title]) => {
      const rows = weaponItems.filter((item) => item.kind === kind);
      const kindGroup = makeDisclosure(title, rows.length, kind === 'blueprint' ? 'border-blue-200 bg-blue-50/40' : 'border-emerald-200 bg-emerald-50/40');
      appendRarityGroups(kindGroup.content, rows, (item) => renderWeaponPowerItem(item, kind === 'equipment'));
      weaponCard.append(kindGroup.details);
    });
    host.append(weaponCard, renderBalanceAssetPower(catalogItems));

    const resourceTop = document.createElement('div'); resourceTop.className = 'grid gap-3 sm:grid-cols-2 xl:grid-cols-3';
    Object.entries(labels.resources).filter(([key]) => key !== 'clearRewardCoins').forEach(([key, label]) => {
      resourceTop.append(numberField(label, `resources.${key}`, config.resources[key], {max: 100000000}));
    });
    Object.entries(labels.resources.clearRewardCoins).forEach(([key, label]) => {
      resourceTop.append(numberField(label, `resources.clearRewardCoins.${key}`, config.resources.clearRewardCoins[key], {max: 1000000}));
    });
    host.append(resourceTop);

    const catalogCard = document.createElement('section'); catalogCard.className = 'grid gap-4 xl:grid-cols-2';
    const shop = document.createElement('div'); shop.className = 'rounded-xl border border-violet-100 p-3';
    const shopTitle = document.createElement('h3'); shopTitle.className = 'mb-2 text-xs font-bold text-violet-900'; shopTitle.textContent = '商店价格（金币）';
    const shopWrap = document.createElement('div'); shopWrap.className = 'resource-table-wrap rounded-lg border border-violet-100';
    const shopTable = document.createElement('table'); shopTable.className = 'resource-table';
    shopTable.innerHTML = '<thead><tr><th>商品名称与编号</th><th>价格（金​​币）</th></tr></thead><tbody></tbody>';
    renderRows(shopTable.querySelector('tbody'), config.resources.shopPrices, 'resources.shopPrices');
    shopWrap.append(shopTable); shop.append(shopTitle, shopWrap);

    const craft = document.createElement('div'); craft.className = 'rounded-xl border border-violet-100 p-3';
    const craftTitle = document.createElement('h3'); craftTitle.className = 'mb-2 text-xs font-bold text-violet-900'; craftTitle.textContent = '武器制作材料';
    const craftWrap = document.createElement('div'); craftWrap.className = 'resource-table-wrap rounded-lg border border-violet-100';
    const craftTable = document.createElement('table'); craftTable.className = 'resource-table';
    craftTable.innerHTML = '<thead><tr><th>稀有度</th><th>武器碎片</th><th>通关之证</th></tr><tbody></tbody>';
    const craftBody = craftTable.querySelector('tbody');
    Object.entries(config.resources.weaponCraftCosts || {}).forEach(([rarity, values]) => {
      const row = document.createElement('tr'); row.append(tableCell(rarityLabels[rarity] || rarity));
      ['weaponFragments', 'completionCertificates'].forEach((key) => {
        const cell = document.createElement('td'); const input = document.createElement('input');
        input.type = 'number'; input.min = '0'; input.max = '10000'; input.step = '1'; input.value = String(values[key]);
        input.dataset.configPath = `resources.weaponCraftCosts.${rarity}.${key}`; cell.append(input); row.append(cell);
      });
      craftBody.append(row);
    });
    craftWrap.append(craftTable); craft.append(craftTitle, craftWrap);
    catalogCard.append(shop, craft); host.append(catalogCard);
  }

  function renderGachaProbabilities() {
    const body = $('gachaProbabilityRows'); body.replaceChildren();
    (state.config.gacha.itemProbabilities || []).forEach((item) => {
      const row = document.createElement('tr');
      const category = item.category || (item.kind === 'armor' ? 'armor' : item.kind === 'pet' ? 'pet' : item.kind === 'card' ? 'tarot' : 'weapon');
      const categoryName = {weapon: '武器', armor: '防具', pet: '宠物', tarot: '塔罗牌'}[category] || category;
      row.append(tableCell(item.name), tableCell(categoryName), tableCell(rarityLabels[item.rarity] || item.rarity));
      const probabilityCell = document.createElement('td'); const input = document.createElement('input');
      input.type = 'number'; input.min = '0'; input.max = '100'; input.step = '0.000001';
      input.value = item.probability == null ? '' : String(item.probability);
      input.placeholder = item.probability == null ? '尚未设置概率' : '';
      input.dataset.gachaItemId = item.itemId;
      input.addEventListener('input', updateProbabilityTotal);
      probabilityCell.append(input); row.append(probabilityCell); body.append(row);
    });
    updateProbabilityTotal();
  }

  function updateProbabilityTotal() {
    const inputs = Array.from(document.querySelectorAll('[data-gacha-item-id]'));
    const totalUnits = inputs.reduce((sum, input) => sum + Math.round((Number(input.value) || 0) * 1000000), 0);
    const total = totalUnits / 1000000;
    const invalidProbability = inputs.some((input) => {
      const value = Number(input.value);
      return input.value.trim() === '' || !Number.isFinite(value) || value < 0 || value > 100
        || Math.abs(value - Math.round(value * 1000000) / 1000000) > 0.000000001;
    });
    const expected = {ordinary: 60000000, advanced: 28000000, rare: 10000000, legendary: 2000000};
    const qualityTotals = Object.fromEntries(Object.keys(expected).map((rarity) => [rarity, []]));
    inputs.forEach((input) => {
      const item = state.config.gacha.itemProbabilities.find((entry) => entry.itemId === input.dataset.gachaItemId);
      if (item && qualityTotals[item.rarity]) qualityTotals[item.rarity].push(Math.round((Number(input.value) || 0) * 1000000));
    });
    const invalidQuality = Object.entries(qualityTotals).some(([rarity, values]) =>
      !values.length || values.reduce((sum, value) => sum + value, 0) !== expected[rarity]
      || Math.max(...values) - Math.min(...values) > 1);
    const totalLabel = total.toFixed(6).replace(/0+$/, '').replace(/\.$/, '');
    $('gachaProbabilityTotal').textContent = `概率合计 ${totalLabel}%${invalidQuality ? ' · 品质分配待校正' : ''}`;
    $('gachaProbabilityTotal').classList.toggle('text-rose-600', invalidProbability || totalUnits !== 100000000 || invalidQuality);
  }

  function balanceGachaProbabilities() {
    const totals = {ordinary: 60, advanced: 28, rare: 10, legendary: 2};
    const groups = Object.fromEntries(Object.keys(totals).map((rarity) => [rarity, []]));
    document.querySelectorAll('[data-gacha-item-id]').forEach((input) => {
      const item = state.config.gacha.itemProbabilities.find((entry) => entry.itemId === input.dataset.gachaItemId);
      if (item && groups[item.rarity]) groups[item.rarity].push({input, item});
    });
    Object.entries(groups).forEach(([rarity, peers]) => {
      if (!peers.length) return;
      peers.sort((a, b) => {
        const left = String(a.item.itemId || '');
        const right = String(b.item.itemId || '');
        return left < right ? -1 : left > right ? 1 : 0;
      });
      const totalUnits = totals[rarity] * 1000000;
      const eachUnits = Math.floor(totalUnits / peers.length);
      const remainderUnits = totalUnits % peers.length;
      peers.forEach(({input}, index) => {
        const units = eachUnits + (index < remainderUnits ? 1 : 0);
        input.value = String(units / 1000000);
      });
    });
    updateProbabilityTotal();
  }

  function readConfigForm() {
    const config = JSON.parse(JSON.stringify(state.config));
    document.querySelectorAll('[data-config-path]').forEach((input) => {
      const raw = String(input.value || '').trim();
      const numeric = Number(raw);
      if (raw === '' || !Number.isFinite(numeric)) throw new Error('数值必须填写有效数字');
      setPath(config, input.dataset.configPath, numeric);
    });
    config.gacha.itemProbabilities = config.gacha.itemProbabilities.map((item) => {
      const input = document.querySelector(`[data-gacha-item-id="${CSS.escape(item.itemId)}"]`);
      if (!input) return item;
      const raw = input.value.trim();
      return Object.assign({}, item, {probability: raw === '' ? null : Number(raw)});
    });
    return config;
  }

  const catalogLabels = {weapon: '武器', armor: '防具', pet: '宠物', tarot: '塔罗牌'};
  const fixedShopItemIds = new Set(['best-sword-blueprint', 'no-injury-blade-blueprint', 'abandoned-cat']);
  const rarityOrder = ['ordinary', 'advanced', 'rare', 'legendary'];
  const rarityLabels = {
    ordinary: '普通', advanced: '高级', rare: '稀有', legendary: '传说',
  };
  const rarityColors = {
    ordinary: 'border-slate-200 bg-slate-50 text-slate-700',
    advanced: 'border-sky-200 bg-sky-50 text-sky-800',
    rare: 'border-violet-200 bg-violet-50 text-violet-800',
    legendary: 'border-amber-200 bg-amber-50 text-amber-900',
  };
  const petRaceLabels = {
    dragon: '龙族', human: '人族', beast: '兽族', slime: '史莱姆族', elf: '精灵族', undead: '亡灵族',
  };
  const petRaceColors = {
    dragon: 'border-rose-200 bg-rose-50', human: 'border-sky-200 bg-sky-50',
    beast: 'border-emerald-200 bg-emerald-50', slime: 'border-lime-200 bg-lime-50',
    elf: 'border-fuchsia-200 bg-fuchsia-50', undead: 'border-indigo-200 bg-indigo-50',
    other: 'border-slate-200 bg-slate-50',
  };
  const petRacesByAssetId = {
    'young-dragon': 'dragon', 'fire-dragon': 'dragon', 'frost-dragon': 'dragon', 'dragon-king': 'dragon', bajie: 'dragon',
    apprentice: 'human', swordsman: 'human', knight: 'human', king: 'human',
    'stray-cat': 'beast', 'shadow-cat': 'beast', 'spirit-cat': 'beast', 'nine-tail-fox': 'beast',
    'abandoned-cat': 'beast', 'rare-cat': 'beast',
    'small-slime': 'slime', 'venom-slime': 'slime', 'clone-slime': 'slime', 'slime-king-pet': 'slime',
    'young-elf': 'elf', 'healing-elf': 'elf', 'wisdom-elf': 'elf', 'life-elf': 'elf',
    skeleton: 'undead', ghost: 'undead', necromancer: 'undead', 'undead-dragon-king': 'undead',
  };
  const armorEffectFields = [
    ['damageReductionRate', '受击减伤', 'percent'], ['maxHpBonusRate', '最大生命加成', 'percent'],
    ['shieldOnRunStart', '开局护盾', 'number'], ['counterChance', '反伤概率', 'percent'],
    ['counterDamage', '反伤伤害', 'number'], ['dodgeChance', '闪避概率', 'percent'],
    ['healEveryCorrectCount', '答对几题回血', 'integer'], ['healMaxHpRate', '回血比例', 'percent'],
  ];
  function armorEffectDefaults(rarity, slot) {
    const rate = {ordinary: 0.2, advanced: 0.3, rare: 0.4, legendary: 0.5}[rarity] ?? 0.2;
    const effects = {
      damageReductionRate: 0, maxHpBonusRate: 0, shieldOnRunStart: 0, counterChance: 0,
      counterDamage: 0, dodgeChance: 0, healEveryCorrectCount: 5, healMaxHpRate: 0,
    };
    if (slot === 'head') effects.damageReductionRate = rate;
    if (slot === 'chest') effects.maxHpBonusRate = rate;
    if (slot === 'leftHand') effects.shieldOnRunStart = {ordinary: 20, advanced: 30, rare: 40, legendary: 50}[rarity] ?? 20;
    if (slot === 'rightHand') {
      effects.counterChance = rate;
      effects.counterDamage = {ordinary: 5, advanced: 8, rare: 12, legendary: 15}[rarity] ?? 5;
    }
    if (slot === 'leftLeg') effects.dodgeChance = rate;
    if (slot === 'rightLeg') effects.healMaxHpRate = rate;
    return effects;
  }
  const damageTypeLabels = {blade: '刀剑伤害', magic: '法术伤害', blunt: '钝器伤害', ranged: '远程伤害'};
  const petSkillLabels = {
    'dragon-combo-5': '龙族连击（连续答对 5 题）', 'dragon-combo-4': '龙族连击（连续答对 4 题）',
    'dragon-combo-3': '龙族连击（连续答对 3 题）', 'damage-reduction-10': '受击减伤 10%',
    'start-shield-20': '开局获得 20 点护盾', 'guardian-king': '守护之王',
    'cat-combo-3-10': '兽族连击（连续答对 3 题，效果 10%）',
    'cat-combo-3-20': '兽族连击（连续答对 3 题，效果 20%）',
    'cat-combo-2-30': '兽族连击（连续答对 2 题，效果 30%）',
    'wrong-dodge-20': '答错时有 20% 概率闪避', 'wrong-dodge-30': '答错时有 30% 概率闪避',
    'wrong-dodge-40': '答错时有 40% 概率闪避', 'heal-every-5-10': '每答对 5 题恢复 10% 生命值',
    'heal-every-5-15': '每答对 5 题恢复 15% 生命值', 'heal-every-5-20': '每答对 5 题恢复 20% 生命值',
    'soul-extra-1': '额外获得 1 次灵魂次数', 'death-prevention-1': '抵挡 1 次致命伤害',
    'soul-extra-2-death-prevention-2': '额外获得 2 次灵魂次数，并抵挡 2 次致命伤害',
  };
  function localizeTerms(value) {
    const text = String(value || '');
    if (petSkillLabels[text]) return petSkillLabels[text];
    return text.replace(/\b(blade|magic|blunt|ranged)\b/g, (term) => damageTypeLabels[term] || term);
  }

  const weaponEffectsByLevel = {
    'best-sword': ['不可升级。'],
    'best-magic-wand': ['不可升级。'],
    'best-hammer': ['不可升级。'],
    'best-bow': ['不可升级。'],
    'road-warden-sword': ['第 2 次答错时扣 50 金币。', '第 3 次答错时扣 50 金币。', '第 1 次答错时扣 50 金币。'],
    'wrong-answer-staff': ['错题复答正确时额外削减 1 层。', '错题复答正确时额外削减 2 层。', '错题复答正确时额外削减 3 层。'],
    'combo-dagger': ['连续答对 3 题后，下一题伤害提高 10%。', '连续答对 3 题后，下一题伤害提高 20%。', '连续答对 3 题后，下一题伤害提高 30%。'],
    'precision-pistol': ['答对时有 10% 概率造成双倍伤害。', '答对时有 20% 概率造成双倍伤害。', '答对时有 30% 概率造成双倍伤害。'],
    'speed-staff': ['答对限时题且用时不超过 5 秒，伤害提高 50%。', '答对限时题且用时不超过 7 秒，伤害提高 50%。', '答对限时题且用时不超过 10 秒，伤害提高 50%。'],
    'fortune-sword': ['造成伤害的 1/4 转化为金币。', '造成伤害的 1/3 转化为金币。', '造成伤害的 1/2 转化为金币。'],
    'armor-piercing-gun': ['无视护甲，武器攻击力直接伤害怪物血量。', '无视护甲，武器攻击力直接伤害怪物血量。', '无视护甲，武器攻击力直接伤害怪物血量。'],
    'counter-hammer': ['答错时反伤 10 点。', '答错时反伤 15 点。', '答错时反伤 20 点。'],
    'fortune-staff': ['造成伤害的 1/10 转化为钻石。', '造成伤害的 1/9 转化为钻石。', '造成伤害的 1/8 转化为钻石。'],
    'no-injury-blade': ['连续答对 5 题后，下一题造成双倍伤害。', '连续答对 4 题后，下一题造成双倍伤害。', '连续答对 3 题后，下一题造成双倍伤害。'],
    'no-injury-blade-2': ['满血时伤害提高 25%。', '满血时伤害提高 25%。', '满血时伤害提高 25%。'],
    'cloud-piercing-bow': ['对护甲造成伤害的 25% 同时伤害血量。', '对护甲造成伤害的 25% 同时伤害血量。', '对护甲造成伤害的 50% 同时伤害血量。'],
    'time-blade': ['答对限时题且用时不超过 5 秒，伤害提高 50%。', '答对限时题且用时不超过 7 秒，伤害提高 50%。', '答对限时题且用时不超过 10 秒，伤害提高 50%。'],
    'laser-gun': ['答对初始题攻击有 100% 概率触发暴击，造成双倍伤害。', '答对初始题攻击有 100% 概率触发暴击，造成双倍伤害。', '答对初始题攻击有 100% 概率触发暴击，造成双倍伤害。'],
  };

  function weaponPowerLevels(item) {
    const weaponId = item.itemId.endsWith('-blueprint') ? item.itemId.slice(0, -'-blueprint'.length) : item.itemId;
    const configured = state.config?.combat?.weaponPower?.[weaponId] || {};
    const base = Number(configured.base ?? item.powerBonus ?? 0);
    const perLevel = Number(configured.perLevel ?? 0);
    const maxLevel = item.rarity === 'ordinary' ? 0 : 2;
    return Array.from({length: maxLevel + 1}, (_, level) => {
      const specialBonus = weaponId === 'cloud-piercing-bow' && level >= 1 ? 2 : 0;
      return `${level}级 ${base + perLevel * level + specialBonus}`;
    });
  }

  function weaponEffectText(item) {
    const weaponId = item.itemId.endsWith('-blueprint') ? item.itemId.slice(0, -'-blueprint'.length) : item.itemId;
    const levels = weaponEffectsByLevel[weaponId];
    if (!levels) return localizeTerms(item.effect || item.description || '—');
    const maxLevel = item.rarity === 'ordinary' ? 0 : 2;
    return Array.from({length: maxLevel + 1}, (_, level) =>
      `${level}级：${levels[Math.min(level, levels.length - 1)]}`).join(' ');
  }

  const armorSlotLabels = {head: '头部', chest: '胸部', leftHand: '左手', rightHand: '右手', leftLeg: '左腿', rightLeg: '右腿'};

  function makeDisclosure(title, count, className) {
    const details = document.createElement('details');
    details.className = `rounded-xl border p-3 ${className || 'border-violet-100 bg-white/60'}`;
    const summary = document.createElement('summary');
    summary.className = 'flex cursor-pointer flex-wrap items-center justify-between gap-2 text-sm font-bold text-violet-950';
    const heading = document.createElement('span'); heading.textContent = title;
    const amount = document.createElement('span'); amount.className = 'text-[11px] font-medium text-slate-500'; amount.textContent = `${count} 件`;
    const hint = document.createElement('span'); hint.className = 'text-[10px] font-medium text-violet-700'; hint.textContent = '点击展开 ▾';
    summary.append(heading, amount, hint); details.append(summary);
    const content = document.createElement('div'); content.className = 'mt-3 space-y-3'; details.append(content);
    return {details, content};
  }

  function makeFact(label, value) {
    const fact = document.createElement('div'); fact.className = 'min-w-0 rounded-lg bg-white/70 px-3 py-2';
    const caption = document.createElement('span'); caption.className = 'block text-[10px] text-slate-500'; caption.textContent = label;
    const text = document.createElement('span'); text.className = 'mt-1 block break-words text-xs font-semibold text-slate-800';
    text.textContent = String(value == null || value === '' ? '未设置' : value);
    fact.append(caption, text); return fact;
  }

  function makeCatalogValueInput(item, key, label, value, settings) {
    const config = settings || {};
    const field = document.createElement('label'); field.className = 'resource-field text-[11px]'; field.append(document.createTextNode(label));
    const input = document.createElement('input'); input.type = 'number'; input.min = String(config.min ?? 0);
    input.max = String(config.max ?? 100000000); input.step = String(config.step ?? 1);
    input.value = value == null ? '' : String(value); input.dataset.catalogItemId = item.itemId; input.dataset.catalogValue = key;
    input.setAttribute('aria-label', `${item.name} ${label}`); field.append(input); return field;
  }

  function renderCatalogItem(item) {
    const card = document.createElement('details'); card.className = 'rounded-xl border border-violet-100 bg-white/80 p-3';
    const summary = document.createElement('summary'); summary.className = 'flex cursor-pointer flex-wrap items-center gap-2 text-xs font-bold text-violet-950';
    const name = document.createElement('span'); name.textContent = item.name || '未命名资产';
    const rarity = document.createElement('span');
    rarity.className = `rounded-full border px-2 py-0.5 text-[10px] ${rarityColors[item.rarity] || rarityColors.ordinary}`;
    rarity.textContent = rarityLabels[item.rarity] || '未分类品质';
    const kind = document.createElement('span'); kind.className = 'rounded-full bg-violet-50 px-2 py-0.5 text-[10px] text-violet-800';
    kind.textContent = item.category === 'weapon' ? (item.kind === 'blueprint' ? '武器蓝图' : '武器成品') : catalogLabels[item.category] || '资产';
    const hint = document.createElement('span'); hint.className = 'text-[10px] font-medium text-violet-700'; hint.textContent = '查看详情 ▾';
    summary.append(name, rarity, kind, hint); card.append(summary);
    const body = document.createElement('div'); body.className = 'mt-3 space-y-3 border-t border-violet-100 pt-3';
    const facts = document.createElement('div'); facts.className = 'grid gap-2 sm:grid-cols-2 xl:grid-cols-4';
    facts.append(makeFact('资产编号', item.itemId));
    if (item.category === 'weapon') {
      const levelInfo = weaponPowerLevels(item).join(' · ');
      facts.append(makeFact('各级战力', levelInfo), makeFact('效果', weaponEffectText(item)));
      facts.append(makeFact('武器类型', damageTypeLabels[(item.damageType || '')] || (item.kind === 'blueprint' ? '蓝图制作后使用' : '按装备效果')));
    } else {
      facts.append(makeFact('基础战力', item.powerBonus), makeFact('效果说明', localizeTerms(item.effect || item.description || '暂无效果说明')));
      if (item.category === 'armor') {
        facts.append(makeFact('装备位置', armorSlotLabels[item.slot] || item.slot), makeFact('生命值加成', `${item.armorHpBonus ?? '未设置'} 点`));
      } else if (item.category === 'pet') {
        const race = petRaceLabels[petRacesByAssetId[item.itemId]] || '其他种族';
        facts.append(makeFact('宠物种族', race));
      }
    }
    body.append(facts);
    if (item.category === 'armor') {
      const effectCard = document.createElement('section'); effectCard.className = 'rounded-lg border border-slate-100 bg-slate-50/70 p-3';
      const heading = document.createElement('h4'); heading.className = 'mb-2 text-[11px] font-bold text-slate-700'; heading.textContent = '防具效果参数（百分比按 0–100 填写）';
      const editor = document.createElement('div'); editor.className = 'grid gap-2 sm:grid-cols-2 xl:grid-cols-4';
      armorEffectFields.forEach(([key, label, format]) => {
        const field = document.createElement('label'); field.className = 'flex items-center justify-between gap-2 text-[10px] text-slate-600';
        field.append(document.createTextNode(label));
        const input = document.createElement('input'); input.type = 'number'; input.min = format === 'integer' ? '1' : '0';
        input.max = format === 'percent' ? '100' : '100000'; input.step = format === 'integer' ? '1' : '0.01';
        const configured = item.armorEffects || armorEffectDefaults(item.rarity, item.slot);
        input.value = String(format === 'percent' ? Number(configured[key] || 0) * 100 : configured[key] ?? 0);
        input.dataset.catalogItemId = item.itemId; input.dataset.catalogArmorEffect = key; input.dataset.catalogArmorEffectFormat = format;
        input.setAttribute('aria-label', `${item.name} ${label}`); field.append(input); editor.append(field);
      });
      effectCard.append(heading, editor); body.append(effectCard);
    }
    const settings = document.createElement('section'); settings.className = 'grid gap-3 rounded-lg border border-violet-100 bg-violet-50/40 p-3 sm:grid-cols-2 xl:grid-cols-4';
    const heading = document.createElement('h4'); heading.className = 'text-[11px] font-bold text-violet-900 sm:col-span-2 xl:col-span-4'; heading.textContent = '上架与购买设置'; settings.append(heading);
    [['listedInShop', '商店上架'], ['listedInGacha', '加入抽卡池']].forEach(([key, label]) => {
      const field = document.createElement('label'); field.className = 'flex items-center gap-2 text-xs text-slate-700';
      const input = document.createElement('input'); input.type = 'checkbox'; input.checked = Boolean(item[key]);
      input.dataset.catalogItemId = item.itemId; input.dataset.catalogFlag = key;
      if (key === 'listedInGacha' && fixedShopItemIds.has(item.itemId)) { input.disabled = true; input.checked = false; }
      input.setAttribute('aria-label', `${item.name} ${label}`); field.append(input, document.createTextNode(label)); settings.append(field);
    });
    settings.append(makeFact('持有限制', item.unique ? '每名学生限有一件' : '不限持有数量'));
    settings.append(makeCatalogValueInput(item, 'shopPrice', '商店价格（金​​币）', item.shopPrice ?? 0, {max: 100000000}));
    settings.append(makeCatalogValueInput(item, 'purchaseLimit', '限购数量（0 为不限）', item.purchaseLimit ?? 1, {max: 1000000}));
    if (item.category === 'armor') settings.append(makeCatalogValueInput(item, 'armorHpBonus', '防具生命值加成', item.armorHpBonus, {max: 100000, step: 1}));
    if (item.category === 'pet') settings.append(makeCatalogValueInput(item, 'petFragmentExchangeCost', '宠物兑换碎片数（留空关闭兑换）', item.petFragmentExchangeCost, {min: 1, max: 1000000, step: 1}));
    body.append(settings); card.append(body); return card;
  }

  function appendRarityGroups(parent, items, renderItem) {
    rarityOrder.forEach((rarity) => {
      const rows = items.filter((item) => item.rarity === rarity);
      if (!rows.length) return;
      const group = makeDisclosure(rarityLabels[rarity], rows.length, rarityColors[rarity]);
      rows.forEach((item) => group.content.append(renderItem(item)));
      parent.append(group.details);
    });
    const unknown = items.filter((item) => !rarityOrder.includes(item.rarity));
    if (unknown.length) {
      const group = makeDisclosure('其他品质', unknown.length, 'border-slate-200 bg-slate-50');
      unknown.forEach((item) => group.content.append(renderItem(item))); parent.append(group.details);
    }
  }

  function renderCatalog() {
    const host = $('catalogItemGroups'); host.replaceChildren();
    const items = state.config?.catalog?.items || [];
    Object.entries(catalogLabels).forEach(([category, label]) => {
      const categoryItems = items.filter((item) => item.category === category);
      const group = makeDisclosure(label, categoryItems.length, 'border-violet-200 bg-violet-50/40');
      if (!categoryItems.length) {
        const empty = document.createElement('p'); empty.className = 'rounded-lg border border-dashed border-violet-200 p-4 text-xs text-slate-500';
        empty.textContent = `还没有登记${label}资产。`; group.content.append(empty); host.append(group.details); return;
      }
      if (category === 'weapon') {
        [['blueprint', '武器蓝图区'], ['equipment', '实际武器区']].forEach(([kind, title]) => {
          const rows = categoryItems.filter((item) => item.kind === kind);
          const kindGroup = makeDisclosure(title, rows.length, kind === 'blueprint' ? 'border-blue-200 bg-blue-50/40' : 'border-emerald-200 bg-emerald-50/40');
          appendRarityGroups(kindGroup.content, rows, renderCatalogItem); group.content.append(kindGroup.details);
        });
      } else if (category === 'pet') {
        const raceOrder = ['dragon', 'human', 'beast', 'slime', 'elf', 'undead'];
        raceOrder.forEach((race) => {
          const rows = categoryItems.filter((item) => petRacesByAssetId[item.itemId] === race);
          if (!rows.length) return;
          const raceGroup = makeDisclosure(petRaceLabels[race], rows.length, petRaceColors[race]);
          appendRarityGroups(raceGroup.content, rows, renderCatalogItem); group.content.append(raceGroup.details);
        });
        const unknown = categoryItems.filter((item) => !petRacesByAssetId[item.itemId] || !raceOrder.includes(petRacesByAssetId[item.itemId]));
        if (unknown.length) {
          const raceGroup = makeDisclosure('其他种族', unknown.length, petRaceColors.other);
          appendRarityGroups(raceGroup.content, unknown, renderCatalogItem); group.content.append(raceGroup.details);
        }
      } else {
        appendRarityGroups(group.content, categoryItems, renderCatalogItem);
      }
      host.append(group.details);
    });
  }

  function addCatalogItem(event) {
    event.preventDefault();
    const form = $('catalogItemForm'); const values = new FormData(form);
    const itemId = String(values.get('itemId') || '').trim();
    if (!itemId || state.config.catalog.items.some((item) => item.itemId === itemId)) {
      $('catalogSaveStatus').textContent = '资产 ID 不能为空或重复。'; return;
    }
    const category = String(values.get('category') || 'weapon');
    const slotValue = String(values.get('slot') || '');
    const slot = category === 'armor' ? slotValue : category === 'weapon' ? 'weapon' : category === 'pet' ? 'pet' : 'card';
    const kind = {weapon: 'equipment', armor: 'armor', pet: 'pet', tarot: 'card'}[category];
    const effect = String(values.get('effect') || '').trim();
    const item = {
      itemId, name: String(values.get('name') || '').trim(), category, kind, slot,
      rarity: String(values.get('rarity') || 'ordinary'), powerBonus: Number(values.get('powerBonus') || 0),
      armorHpBonus: category === 'armor' ? Number(values.get('armorHpBonus')) : null,
      petFragmentExchangeCost: category === 'pet' ? (values.get('petFragmentExchangeCost') === '' ? 3 : Number(values.get('petFragmentExchangeCost'))) : null,
      armorEffects: category === 'armor' ? armorEffectDefaults(String(values.get('rarity') || 'ordinary'), slot) : null,
      effect, description: effect, listedInShop: values.get('listedInShop') === 'on',
      listedInGacha: values.get('listedInGacha') === 'on', shopPrice: Number(values.get('shopPrice') || 0),
      purchaseLimit: Number(values.get('purchaseLimit') || 0), unique: values.get('unique') === 'on',
    };
    if (!item.name) { $('catalogSaveStatus').textContent = '请填写资产名称。'; return; }
    state.config.catalog.items.push(item); form.reset();
    form.elements.powerBonus.value = '0'; form.elements.shopPrice.value = '0'; form.elements.purchaseLimit.value = '1';form.elements.petFragmentExchangeCost.value='3';
    renderCatalog(); $('catalogSaveStatus').textContent = '资产已加入待保存目录；保存后才会进入所选渠道。';
  }

  function collectCatalogEdits() {
    const items = state.config.catalog.items.map((item) => Object.assign({}, item));
    document.querySelectorAll('[data-catalog-item-id]').forEach((input) => {
      const item = items.find((entry) => entry.itemId === input.dataset.catalogItemId);
      if (!item) return;
      if (input.dataset.catalogFlag) item[input.dataset.catalogFlag] = input.checked;
      if (input.dataset.catalogValue) item[input.dataset.catalogValue] = input.value === '' ? null : Number(input.value);
    });
    document.querySelectorAll('[data-catalog-armor-effect]').forEach((input) => {
      const item = items.find((entry) => entry.itemId === input.dataset.catalogItemId);
      if (!item || item.category !== 'armor') return;
      item.armorEffects = item.armorEffects || armorEffectDefaults(item.rarity, item.slot);
      const raw = Number(input.value || 0);
      item.armorEffects[input.dataset.catalogArmorEffect] = input.dataset.catalogArmorEffectFormat === 'percent'
        ? raw / 100 : raw;
    });
    return items;
  }

  async function persistCatalog(statusId, pendingText, successText) {
    const items = collectCatalogEdits();
    const status = $(statusId); if (status) status.textContent = pendingText;
    const button = statusId === 'catalogPowerSaveStatus' ? $('saveCatalogPower') : $('saveCatalog');
    if (button) button.disabled = true;
    try {
      const result = await request('/api/game/resource-management/catalog', {
        method: 'PUT', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({expectedRevision: state.revision, items}),
      });
      state.config = result.config; state.revision = Number(result.revision) || state.revision + 1;
      $('resourceConfigRevision').textContent = `配置版本 ${state.revision} · 卡池发布版本 ${state.publishedGachaVersion}`;
      renderCatalog(); renderBalanceEditor(); renderGachaProbabilities();
      if ($(statusId)) $(statusId).textContent = successText;
    } catch (error) { if ($(statusId)) $(statusId).textContent = error.message; }
    finally { if (button) button.disabled = false; }
  }

  async function saveCatalog() {
    await persistCatalog('catalogSaveStatus', '正在保存资产目录…', '资产目录已保存；新上架卡池物品需补齐概率后再发布。');
  }

  async function saveBalanceAssetPower() {
    await persistCatalog('catalogPowerSaveStatus', '正在保存防具与宠物战力…', '防具与宠物战力已保存，将用于后续新轮次。');
  }

  function renderStudents() {
    const host = $('resourceStudentList'); host.replaceChildren();
    const query = String($('resourceStudentSearch').value || '').trim().toLocaleLowerCase();
    const visible = state.students.filter((student) =>
      [student.name, student.grade, student.class_name].some((value) => String(value || '').toLocaleLowerCase().includes(query))
    );
    if (!visible.length) {
      const empty = document.createElement('p'); empty.className = 'p-3 text-center text-xs text-slate-400';
      empty.textContent = state.students.length ? '没有匹配的学生' : '暂无学生档案'; host.append(empty); return;
    }
    visible.forEach((student) => {
      const button = document.createElement('button'); button.type = 'button';
      button.className = 'w-full rounded-lg border border-transparent px-3 py-2 text-left text-xs hover:bg-violet-50';
      button.setAttribute('aria-current', String(Number(student.id) === Number(state.selectedStudent?.id)));
      const name = document.createElement('strong'); name.className = 'block'; name.textContent = student.name || '未命名学生';
      const meta = document.createElement('small'); meta.className = 'mt-1 block text-slate-500';
      meta.textContent = [student.grade, student.class_name].filter(Boolean).join(' · ') || '学生档案';
      button.append(name, meta); button.addEventListener('click', () => selectStudent(student)); host.append(button);
    });
  }

  function selectStudent(student) {
    const selectionRequest = ++state.studentSelectionRequest;
    state.selectedStudent = student;
    state.resourceSnapshot = null;
    $('resourceStudentEmpty').hidden = true;
    $('saveResourceStudent').disabled = false;
    const form = $('resourceStudentForm');
    ['name', 'grade', 'class_name', 'contact', 'notes'].forEach((field) => {
      form.elements[field].value = String(student[field] || '');
    });
    $('resourceStudentSaveStatus').textContent = '';
    renderStudents();
    void loadStudentGameResources(student, selectionRequest);
  }

  async function loadStudents() {
    $('studentManagementStatus').textContent = '正在读取学生档案…';
    try {
      const data = await request('/api/students');
      state.students = Array.isArray(data.items) ? data.items : [];
      $('studentManagementStatus').textContent = `共 ${state.students.length} 名学生`;
      renderStudents();
      const requestedId = Number(new URLSearchParams(window.location.search).get('studentId'));
      const requestedStudent = requestedId > 0 ? state.students.find((student) => Number(student.id) === requestedId) : null;
      if (requestedStudent) selectStudent(requestedStudent);
    } catch (error) {
      $('studentManagementStatus').textContent = error.message;
    }
  }

  async function loadConfig() {
    $('resourceConfigStatus').textContent = '正在读取配置…';
    try {
      const data = await request('/api/game/resource-management');
      state.config = data.config; state.revision = Number(data.revision) || 0;
      state.publishedGachaVersion = Number(data.publishedGachaVersion) || 0;
      $('resourceConfigRevision').textContent = `配置版本 ${state.revision} · 卡池发布版本 ${state.publishedGachaVersion}`;
      $('resourceConfigStatus').textContent = '';
      renderBalanceEditor(); renderCatalog(); renderGachaProbabilities();
    } catch (error) {
      $('resourceBalanceEditor').textContent = error.message;
      $('resourceConfigStatus').textContent = error.message;
    }
  }

  async function saveStudent(event) {
    event.preventDefault();
    if (!state.selectedStudent) return;
    const form = $('resourceStudentForm'); const button = $('saveResourceStudent');
    const body = Object.fromEntries(['name', 'grade', 'class_name', 'contact', 'notes'].map((key) => [key, form.elements[key].value]));
    button.disabled = true; $('resourceStudentSaveStatus').textContent = '正在保存…';
    try {
      const updated = await request(`/api/students/${encodeURIComponent(state.selectedStudent.id)}`, {
        method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body),
      });
      state.selectedStudent = updated;
      state.students = state.students.map((student) => Number(student.id) === Number(updated.id) ? updated : student);
      $('resourceStudentSaveStatus').textContent = '学生资料已保存';
      $('studentManagementStatus').textContent = `共 ${state.students.length} 名学生`;
      renderStudents();
    } catch (error) { $('resourceStudentSaveStatus').textContent = error.message; }
    finally { button.disabled = false; }
  }

  async function saveConfig() {
    const button = $('saveResourceConfig'); button.disabled = true;
    $('resourceConfigStatus').textContent = '正在保存…';
    try {
      const config = readConfigForm();
      const result = await request('/api/game/resource-management', {
        method: 'PUT', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({expectedRevision: state.revision, config}),
      });
      state.config = result.config; state.revision = Number(result.revision) || state.revision + 1;
      $('resourceConfigRevision').textContent = `配置版本 ${state.revision} · 卡池发布版本 ${state.publishedGachaVersion}`;
      $('resourceConfigStatus').textContent = '设置和卡池草稿已保存；发布卡池需先补齐所有概率并使总和为 100%。';
      renderBalanceEditor(); renderGachaProbabilities();
    } catch (error) { $('resourceConfigStatus').textContent = error.message; }
    finally { button.disabled = false; }
  }

  async function publishGacha() {
    const button = $('publishGacha'); button.disabled = true;
    $('resourceConfigStatus').textContent = '正在校验并发布卡池…';
    try {
      const result = await request('/api/game/resource-management/publish-gacha', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({expectedRevision: state.revision}),
      });
      state.revision = Number(result.revision) || state.revision + 1;
      state.publishedGachaVersion = Number(result.publishedGachaVersion) || state.publishedGachaVersion;
      $('resourceConfigRevision').textContent = `配置版本 ${state.revision} · 卡池发布版本 ${state.publishedGachaVersion}`;
      $('resourceConfigStatus').textContent = `卡池已发布为版本 ${state.publishedGachaVersion}。`;
    } catch (error) { $('resourceConfigStatus').textContent = error.message; }
    finally { button.disabled = false; }
  }

  function collectResourceSyncPayload() {
    if (!state.config) throw new Error('资源配置尚未载入完成');
    const config = JSON.parse(JSON.stringify(state.config));
    document.querySelectorAll('[data-config-path]').forEach((input) => {
      const path = String(input.dataset.configPath || '');
      if (!path.startsWith('combat.') && !path.startsWith('resources.')) return;
      const raw = String(input.value || '').trim();
      const numeric = Number(raw);
      if (raw === '' || !Number.isFinite(numeric)) throw new Error('数值必须填写有效数字');
      setPath(config, path, numeric);
    });
    return {
      contractVersion: 1,
      combat: config.combat,
      resources: config.resources,
      catalog: {items: collectCatalogEdits()},
    };
  }

  async function syncResourceConfigToCloud() {
    const button = $('syncResourceConfig');
    const status = $('resourceCloudSyncStatus');
    button.disabled = true;
    status.textContent = '正在保存并同步战力、资源和资产配置…';
    try {
      const config = collectResourceSyncPayload();
      const result = await request('/api/game/resource-management/sync-cloud', {
        method: 'PUT', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({expectedRevision: state.revision, config}),
      });
      state.revision = Number(result.localRevision) || state.revision + 1;
      state.config.combat = config.combat;
      state.config.resources = config.resources;
      state.config.catalog = config.catalog;
      $('resourceConfigRevision').textContent = `配置版本 ${state.revision} · 卡池发布版本 ${state.publishedGachaVersion}`;
      renderBalanceEditor(); renderCatalog();
      status.textContent = result.message || (result.cloudSynced ? '已同步到云端。' : '本地已保存，云端尚未同步。');
      status.classList.toggle('text-rose-600', !result.cloudSynced);
      status.classList.toggle('text-emerald-700', Boolean(result.cloudSynced));
    } catch (error) {
      status.textContent = error.message;
      status.classList.add('text-rose-600');
      status.classList.remove('text-emerald-700');
    } finally { button.disabled = false; }
  }

  function bindTabs() {
    document.querySelectorAll('[data-resource-tab]').forEach((button) => {
      button.addEventListener('click', () => {
        const tab = button.dataset.resourceTab;
        document.querySelectorAll('[data-resource-tab]').forEach((item) => item.setAttribute('aria-selected', String(item === button)));
        document.querySelectorAll('.resource-tab-panel').forEach((panel) => {
          const active = panel.id === `resourceTab-${tab}`;
          panel.hidden = !active; panel.classList.toggle('hidden', !active);
        });
      });
    });
  }

  document.addEventListener('DOMContentLoaded', () => {
    bindTabs();
    $('resourceStudentSearch').addEventListener('input', renderStudents);
    $('resourceStudentForm').addEventListener('submit', saveStudent);
    $('resourceStudentCorrectionForm').addEventListener('submit', submitStudentResourceCorrection);
    $('resourceStudentCorrectionOperation').addEventListener('change', (event) => {
      const value = $('resourceStudentCorrectionValue');
      value.min = event.target.value === 'set' ? '0' : '';
      value.placeholder = event.target.value === 'set' ? '目标数量（非负整数）' : '例如 10 或 -10';
    });
    $('catalogItemForm').addEventListener('submit', addCatalogItem);
    $('saveCatalog').addEventListener('click', saveCatalog);
    $('resourceBalanceEditor').addEventListener('click', (event) => {
      if (event.target.closest('#saveCatalogPower')) void saveBalanceAssetPower();
    });
    $('saveResourceConfig').addEventListener('click', saveConfig);
    $('syncResourceConfig').addEventListener('click', syncResourceConfigToCloud);
    $('balanceGachaProbabilities').addEventListener('click', balanceGachaProbabilities);
    $('publishGacha').addEventListener('click', publishGacha);
    void Promise.all([loadStudents(), loadConfig()]);
  });
}());
