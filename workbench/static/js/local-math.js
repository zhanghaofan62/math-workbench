/* First-party text-node renderer. No CDN, fonts, HTML parsing, or eval. */
(function () {
  'use strict';
  window.renderWorkbenchMath = function (root) {
    if (!root || !window.katex || typeof window.katex.render !== 'function') return;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT), pending = [];
    while (walker.nextNode()) {
      const node = walker.currentNode;
      if (node.parentElement && !node.parentElement.closest('script,style,textarea,pre,code,math,.katex,[contenteditable=true]') && /[$\\]/.test(node.data)) pending.push(node);
    }
    for (const node of pending) {
      const pattern = /\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\]|\\\(([^\n]+?)\\\)|(?<![\\$])\$(?!\$)([^\n$]+?)\$/g;
      let start = 0, m; const frag = document.createDocumentFragment();
      while ((m = pattern.exec(node.data))) {
        frag.append(node.data.slice(start,m.index)); const span = document.createElement('span');
        try { window.katex.render(m[1] || m[2] || m[3] || m[4], span, {output:'mathml',displayMode:!!(m[1] || m[2]),throwOnError:false,trust:false}); }
        catch (_) { span.textContent = m[0]; }
        frag.append(span); start = m.index + m[0].length;
      }
      if (start) { frag.append(node.data.slice(start));node.replaceWith(frag); }
    }
  };
})();
