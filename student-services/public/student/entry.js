(function () {
  'use strict';
  var API = '/dungeon-game/api';
  var GAME_PATH = '/dungeon-game/';
  var SUMMONER_PATH = '/summoner-game/student.html';
  var $ = function (id) { return document.getElementById(id); };

  var state = { name: '', tab: 'upload', gameMode: '', summonerLoaded: false };

  function setStatus(text, ok) {
    var node = $('loginStatus');
    node.textContent = text || '';
    node.className = 'status' + (ok ? ' ok' : '');
  }

  function apiJson(path, options) {
    return fetch(API + path, Object.assign({ credentials: 'same-origin' }, options || {})).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (data) {
        if (!res.ok) {
          var detail = data && data.detail;
          var message = typeof detail === 'string' ? detail : (detail && detail.message) || ('HTTP ' + res.status);
          throw new Error(message);
        }
        return data;
      });
    });
  }

  function addParam(url) {
    if (!url) return url;
    return url + (url.indexOf('?') >= 0 ? '&' : '?') + 'v=' + Date.now();
  }

  function showApp(name) {
    state.name = name || '';
    $('whoName').textContent = state.name || '同学';
    $('loginView').hidden = true;
    $('appView').hidden = false;
    switchTab(state.tab);
  }

  function showLogin(name) {
    $('appView').hidden = true;
    $('loginView').hidden = false;
    setSummonerLandscape(false);
    if (name) $('studentName').value = name;
  }

  function ensureSummoner() {
    if (state.summonerLoaded) return;
    state.summonerLoaded = true;
    var frame = $('summonerFrame');
    frame.addEventListener('load', function () {
      if (landscapeOn) postLandscapeState(true);
      updateLandscapeFallback();
    });
    frame.src = addParam(SUMMONER_PATH);
  }

  function openGame(mode) {
    if (state.gameMode === mode) return;
    state.gameMode = mode;
    var url = mode === 'upload' ? GAME_PATH + '?upload=1' : GAME_PATH;
    $('gameFrame').src = url;
  }

  /* ── 召唤师横屏（2026-11-29）────────────────────────────
     把 iframe 的宽高互换再转 90°，iframe 内部就是横屏视口。
     不依赖系统方向锁，iPhone 竖屏锁定开着也能用。 */
  var landscapeOn = false;

  function summonerFrame() { return $('summonerFrame'); }

  function refreshLandscapeGeometry() {
    if (!landscapeOn) return;
    var frame = summonerFrame();
    var stage = document.querySelector('.stage');
    var w = stage.clientWidth;
    var h = stage.clientHeight;
    frame.style.position = 'absolute';
    frame.style.left = '0';
    frame.style.top = '0';
    frame.style.transformOrigin = 'top left';
    if (w > h) {
      /* 手机已经物理横过来了：不用再转，直接铺满 */
      frame.style.transform = 'none';
      frame.style.width = '100%';
      frame.style.height = '100%';
    } else {
      frame.style.width = h + 'px';
      frame.style.height = w + 'px';
      frame.style.transform = 'rotate(90deg) translateY(-100%)';
    }
  }

  function setSummonerLandscape(on) {
    landscapeOn = !!on;
    document.body.classList.toggle('is-landscape', landscapeOn);
    var frame = summonerFrame();
    frame.style.cssText = '';
    if (landscapeOn) refreshLandscapeGeometry();
    updateLandscapeButton();
    updateLandscapeFallback();
    syncLandscapeWatch();
    postLandscapeState(landscapeOn);
  }

  /* 告诉 iframe 里的游戏「现在是父页面横屏」：游戏据此在顶栏显示「退出横屏」 */
  function postLandscapeState(on) {
    try {
      var win = summonerFrame().contentWindow;
      if (win) win.postMessage({ type: 'summoner:landscape:state', on: !!on }, location.origin);
    } catch (e) { }
  }

  /* 有弹窗（引导 / 准备 / 答题卡）盖住游戏顶栏时，用这个同样旋转过的按钮退出；
     没弹窗时用游戏自己的「退出横屏」，别在棋盘上盖一个多余按钮。
     页面还没加载出来（白屏 / 网络慢）也显示，保证横屏后一定有出口。 */
  function summonerNeedsFallback() {
    var doc;
    try { doc = summonerFrame().contentDocument; } catch (e) { return true; }
    if (!doc || !doc.body || doc.readyState === 'loading') return true;
    try { if (doc.location.href === 'about:blank') return true; } catch (e) { }
    return !!doc.querySelector('dialog[open]');
  }

  /* 横屏期间盯着游戏里有没有弹窗：答题卡/准备页一盖住游戏顶栏和左下角退出按钮，
     这里就要把父页面的「退出横屏」亮出来（否则学生被弹窗挡住，找不到出口）。 */
  var landscapeWatch = 0;
  function syncLandscapeWatch() {
    if (landscapeOn && !landscapeWatch) {
      landscapeWatch = setInterval(updateLandscapeFallback, 800);
    } else if (!landscapeOn && landscapeWatch) {
      clearInterval(landscapeWatch);
      landscapeWatch = 0;
    }
  }

  function updateLandscapeFallback() {
    var btn = $('landscapeFallback');
    if (!btn) return;
    if (!landscapeOn) { btn.hidden = true; return; }
    var show = summonerNeedsFallback();
    btn.hidden = !show;
    if (!show) return;
    var vw = window.innerWidth;
    var vh = window.innerHeight;
    var stage = document.querySelector('.stage');
    var pseudo = stage.clientHeight > stage.clientWidth;
    if (pseudo) {
      /* 旋转后的按钮：内容坐标里的右上角 → 物理坐标右下角；文字方向与游戏一致 */
      btn.style.left = (vw - 77) + 'px';
      btn.style.top = (vh - 77) + 'px';
      btn.style.right = 'auto';
      btn.style.transform = 'rotate(90deg)';
    } else {
      btn.style.left = 'auto';
      btn.style.right = '12px';
      btn.style.top = '12px';
      btn.style.transform = 'none';
    }
  }

  /* 顶栏「⟳ 横屏」：只在「召唤师标签 + 触屏竖屏」出现，
     这样刚点进召唤师、还停留在引导/准备页时也能直接横过来 */
  function updateLandscapeButton() {
    var btn = $('landscapeBtn');
    if (!btn) return;
    var touch = (navigator.maxTouchPoints || 0) > 0 || ('ontouchstart' in window);
    var portrait = true;
    try { portrait = window.matchMedia('(orientation: portrait)').matches; } catch (e) { }
    btn.hidden = !(state.tab === 'summoner' && touch && portrait && !landscapeOn);
  }

  function switchTab(tab) {
    state.tab = tab;
    if (landscapeOn && tab !== 'summoner') setSummonerLandscape(false);
    Array.prototype.forEach.call(document.querySelectorAll('.tab'), function (button) {
      button.classList.toggle('is-active', button.getAttribute('data-tab') === tab);
    });
    var paneName = tab === 'summoner' ? 'summoner' : 'game';
    Array.prototype.forEach.call(document.querySelectorAll('.pane'), function (pane) {
      pane.classList.toggle('is-active', pane.getAttribute('data-pane') === paneName);
    });
    if (tab === 'summoner') ensureSummoner();
    else if (tab === 'upload') openGame('upload');
    else openGame('dungeon');
    updateLandscapeButton();
  }

  function login(name) {
    var trimmed = String(name || '').trim();
    if (!trimmed) { setStatus('请先填写自己的名字'); return; }
    $('loginButton').disabled = true;
    setStatus('正在进入…', true);
    apiJson('/portal/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ studentName: trimmed })
    }).then(function (data) {
      var realName = (data && data.session && data.session.studentName) || trimmed;
      try { sessionStorage.setItem('privateDemoSeat', realName); } catch (_) { }
      setStatus('');
      showApp(realName);
      
    }).catch(function (error) {
      setStatus(error.message || '进入失败，请确认名字后重试');
    }).then(function () {
      $('loginButton').disabled = false;
    });
  }
  /* 已有会话（12 小时内）直接进；否则显示登录页。 */
  function boot() {
    var remembered = '';
    try { remembered = sessionStorage.getItem('privateDemoSeat') || ''; } catch (_) { }
    if (remembered) $('studentName').value = remembered;
    apiJson('/portal/snapshot').then(function (data) {
      var name = (data && data.student && data.student.studentName) || remembered;
      if (name) {
        try { sessionStorage.setItem('privateDemoSeat', name); } catch (_) { }
        showApp(name);
        
      } else {
        showLogin(remembered);
      }
    }).catch(function () {
      showLogin(remembered);
    });
  }
  $('loginForm').addEventListener('submit', function (event) {
    event.preventDefault();
    login($('studentName').value);
  });

  Array.prototype.forEach.call(document.querySelectorAll('.tab'), function (button) {
    button.addEventListener('click', function () { switchTab(button.getAttribute('data-tab')); });
  });

  /* 召唤师页面里的「⟳ 横屏 / 退出横屏」按钮 → 这里转 iframe，并回 ack 告诉它成功 */
  window.addEventListener('message', function (event) {
    if (event.origin !== location.origin) return;
    var data = event.data || {};
    if (data.type !== 'summoner:landscape') return;
    var frame = summonerFrame();
    var ok = false;
    try {
      ok = event.source === frame.contentWindow && state.tab === 'summoner';
    } catch (err) { ok = false; }
    if (ok) setSummonerLandscape(data.value !== false);
    try { event.source.postMessage({ type: 'summoner:landscape:ack', ok: ok }, location.origin); } catch (err) { }
  });

  $('landscapeFallback').addEventListener('click', function () { setSummonerLandscape(false); });
  $('landscapeBtn').addEventListener('click', function () {
    if (state.tab !== 'summoner') switchTab('summoner');
    setSummonerLandscape(true);
  });

  window.addEventListener('resize', function () {
    updateLandscapeButton();
    if (landscapeOn) {
      refreshLandscapeGeometry();
      updateLandscapeFallback();
    }
  });
  window.addEventListener('orientationchange', function () {
    setTimeout(function () {
      updateLandscapeButton();
      if (landscapeOn) {
        refreshLandscapeGeometry();
        updateLandscapeFallback();
      }
    }, 120);
  });
  setInterval(function () {
    if (landscapeOn) updateLandscapeFallback();
  }, 400);

  $('logoutBtn').addEventListener('click', function () {
    apiJson('/portal/logout', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })
      .catch(function () { })
      .then(function () {
        try { sessionStorage.removeItem('privateDemoSeat'); Object.keys(sessionStorage).filter(k=>k.startsWith('rc-demo.summoner.')).forEach(k=>sessionStorage.removeItem(k)); } catch (_) { }
        state.gameMode = '';
        $('gameFrame').removeAttribute('src');
        window.location.reload();
      });
  });

  if (sessionStorage.getItem('privateDemoSeat')) boot(); else showLogin('Demo-01');
})();
