/** Repair bare percentages and unmatched math delimiters. Both renderers use MathML with trust disabled. */
(function (global) {
  'use strict';

  // ---------- 二、auto-render 吞公式的兜底 ----------

  var LEFTOVER_WRAPPED = '__mathBankAutoRenderLeftoverGuard';
  var BRIDGE_INSTALLED = '__mathBankAutoRenderBridgeInstalled';

  function mathBraceBalance(source) {
    var depth = 0;
    for (var index = 0; index < source.length; index += 1) {
      var char = source.charAt(index);
      if (char === '\\') { index += 1; continue; }
      if (char === '{') depth += 1;
      else if (char === '}') depth -= 1;
    }
    return depth;
  }

  // 只删「多出来的那个 {」：删掉后括号配平才算数，正常公式原样不动。
  function repairMathBraces(body) {
    if (mathBraceBalance(body) === 0) return body;
    if (body.charAt(0) === '{' && mathBraceBalance(body.slice(1)) === 0) return body.slice(1);
    var candidate = body.replace(/\{(?=\s*\\begin\{)/g, '');
    if (candidate !== body && mathBraceBalance(candidate) === 0) return candidate;
    return body;
  }

  // 和 KaTeX auto-render 的 findEndOfMath 同一套扫描：反斜杠跳过、按花括号深度找结束符。
  function findMathEnd(text, delimiter, start) {
    var depth = 0;
    var length = delimiter.length;
    for (var index = start; index < text.length;) {
      var char = text.charAt(index);
      if (depth <= 0 && text.slice(index, index + length) === delimiter) return index;
      if (char === '\\') index += 1;
      else if (char === '{') depth += 1;
      else if (char === '}') depth -= 1;
      index += 1;
    }
    return -1;
  }

  // 容错配对：先按花括号深度找结束符，找不到就退回「下一个同样的分隔符」，
  // 这样一条括号不配平的公式只坑它自己，后面的公式照常渲染。
  function splitMathPieces(text, delimiters) {
    var pieces = [];
    var cursor = 0;
    while (cursor < text.length) {
      var chosen = null;
      var chosenAt = -1;
      for (var index = 0; index < delimiters.length; index += 1) {
        var at = text.indexOf(delimiters[index].left, cursor);
        if (at !== -1 && (chosenAt === -1 || at < chosenAt)) {
          chosenAt = at;
          chosen = delimiters[index];
        }
      }
      if (chosenAt === -1) {
        pieces.push({ text: text.slice(cursor) });
        break;
      }
      if (chosenAt > cursor) pieces.push({ text: text.slice(cursor, chosenAt) });
      var contentStart = chosenAt + chosen.left.length;
      var end = findMathEnd(text, chosen.right, contentStart);
      if (end === -1) end = text.indexOf(chosen.right, contentStart);
      if (end === -1) {
        pieces.push({ text: text.slice(chosenAt) });
        break;
      }
      pieces.push({
        math: text.slice(contentStart, end),
        display: !!chosen.display,
        raw: text.slice(chosenAt, end + chosen.right.length),
      });
      cursor = end + chosen.right.length;
    }
    return pieces;
  }

  function isInsideSkipped(node, scope, ignoredTags) {
    for (var parent = node.parentNode; parent && parent !== scope.parentNode; parent = parent.parentNode) {
      var tag = (parent.nodeName || '').toLowerCase();
      if (ignoredTags.indexOf(tag) !== -1) return true;
      if (typeof parent.className === 'string' && parent.className.indexOf('katex') !== -1) return true;
      if (parent.getAttribute && parent.getAttribute('aria-hidden') === 'true') return true;
    }
    return false;
  }

  // auto-render 走完之后再扫一遍：还带着 $ 的文本节点，逐条公式自己渲染。
  function renderLeftoverMath(scope, options) {
    if (!scope || !katex || typeof katex.render !== 'function') return 0;
    if (!global.document || typeof global.document.createTreeWalker !== 'function') return 0;
    var settings = options || {};
    var delimiters = settings.delimiters || [
      { left: '$$', right: '$$', display: true },
      { left: '$', right: '$', display: false },
    ];
    var ignoredTags = settings.ignoredTags || ['script', 'noscript', 'style', 'textarea', 'pre', 'code', 'option'];

    var walker = global.document.createTreeWalker(scope, 4 /* NodeFilter.SHOW_TEXT */, null, false);
    var pending = [];
    while (walker.nextNode()) {
      var node = walker.currentNode;
      if (!node.nodeValue || node.nodeValue.indexOf('$') === -1) continue;
      if (isInsideSkipped(node, scope, ignoredTags)) continue;
      pending.push(node);
    }
    if (!pending.length) return 0;

    var repaired = 0;
    pending.forEach(function (node) {
      var pieces = splitMathPieces(node.nodeValue, delimiters);
      var fragment = null;
      pieces.forEach(function (piece) {
        if (piece.math === undefined) {
          if (!fragment) return;
          if (piece.text) fragment.appendChild(global.document.createTextNode(piece.text));
          return;
        }
        if (!fragment) fragment = global.document.createDocumentFragment();
        var span = global.document.createElement('span');
        try {
          katex.render(repairMathBraces(piece.math), span, {
            displayMode: piece.display,
            throwOnError: true,
          });
        } catch (error) {
          span = null;
        }
        if (!span) {
          // 真的排不出来：保留源码，老师至少能看到原题、知道该改哪道题。
          fragment.appendChild(global.document.createTextNode(piece.raw));
          return;
        }
        fragment.appendChild(span);
        repaired += 1;
      });
      if (fragment) node.parentNode.replaceChild(fragment, node);
    });
    return repaired;
  }

  function wrapAutoRender(original) {
    if (typeof original !== 'function' || original[LEFTOVER_WRAPPED]) return original;
    var wrapped = function (scope, options) {
      var result = original.apply(this, arguments);
      try {
        renderLeftoverMath(scope, options || {});
      } catch (error) { /* 兜底失败不影响 auto-render 已经排好的内容 */ }
      return result;
    };
    wrapped[LEFTOVER_WRAPPED] = true;
    return wrapped;
  }

  // auto-render 在 guard 之后才加载，所以先挂一个存取器，等它赋值时再包上。
  function installAutoRenderBridge() {
    if (global[BRIDGE_INSTALLED]) return;
    global[BRIDGE_INSTALLED] = true;
    var current = global.renderWorkbenchMath;
    if (typeof current === 'function') {
      global.renderWorkbenchMath = wrapAutoRender(current);
      return;
    }
    try {
      var stored;
      Object.defineProperty(global, 'renderWorkbenchMath', {
        configurable: true,
        enumerable: true,
        get: function () { return stored; },
        set: function (implementation) { stored = wrapAutoRender(implementation); },
      });
    } catch (error) { /* 老浏览器不能重定义属性：放弃兜底，页面保持原行为 */ }
  }

  installAutoRenderBridge();

  // ---------- 一、数学环境里的裸 % 补成 \% ----------

  var INSTALLED_FLAG = '__mathBankKatexPercentGuardInstalled';

  function escapeBarePercent(text) {
    if (typeof text !== 'string' || text.indexOf('%') === -1) return text;
    return text.replace(/\\*%/g, function (matched) {
      var slashes = matched.length - 1;
      // 奇数个反斜杠 = 已经被转义（\%），原样返回。
      if (slashes % 2 === 1) return matched;
      return matched.slice(0, slashes) + '\\%';
    });
  }

  // 供其它渲染器（题库编辑器、讲义页、错题本…）复用同一条规则。
  global.MathBankKatexGuard = {
    escapeBarePercent: escapeBarePercent,
    repairStrayMathBraces: repairMathBraces,
    renderLeftoverMath: renderLeftoverMath
  };

  var katex = global.katex;
  if (!katex || typeof katex.render !== 'function') return;
  if (katex[INSTALLED_FLAG]) return;

  function wrap(name) {
    var original = katex[name];
    if (typeof original !== 'function' || original.__mathBankPercentGuardWrapped) return;
    var wrapped = function (tex) {
      var args = Array.prototype.slice.call(arguments);
      if (typeof args[0] === 'string') {
        args[0] = escapeBarePercent(args[0]);
      }
      var index = name === 'render' ? 2 : 1;
      args[index] = Object.assign({}, args[index] || {}, {output:'mathml', trust:false});
      return original.apply(this, args);
    };
    wrapped.__mathBankPercentGuardWrapped = true;
    katex[name] = wrapped;
  }

  wrap('render');
  wrap('renderToString');

  // 只有两个入口都包装成功才标记已安装，避免半包装状态下重复执行。
  if (katex.render.__mathBankPercentGuardWrapped && katex.renderToString.__mathBankPercentGuardWrapped) {
    katex[INSTALLED_FLAG] = true;
  }
})(typeof window !== 'undefined' ? window : this);