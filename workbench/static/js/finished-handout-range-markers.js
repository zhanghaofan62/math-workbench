/* Read-only, conservative occurrence locator. Not an authorization mechanism.
 *
 * await FinishedHandoutRangeMarkers.attach({root, view, renderDocument})
 * view is the complete server teaching-view response. renderDocument is the SAME
 * trusted synchronous whole-document renderer used for root; it takes (element,
 * source_text). It must sanitize with DOMPurify and must not run source scripts.
 * root must not already contain markers and must not be edited concurrently.
 * Returns {markers:[{block_id, button}], reason}; buttons are always disabled.
 * Never send the returned block_id as a bank question ID or as write authority.
 * All source grammar outside a deliberately small safe subset is unsupported.
 */
(function (global) {
  'use strict';
  const MAX_BYTES = 2 * 1024 * 1024;
  const MAX_SEGMENTS = 1000;
  const LABEL = /^\*\*((?:练习|例|变式)\s*\d+|\d+[．.、])\*\*/;
  const HEX = /^[0-9a-f]{64}$/;
  const ID = /^(?:fhb|fho)-[0-9a-f]{64}$/;
  const encoder = new TextEncoder();

  async function digest(bytes) {
    const result = await global.crypto.subtle.digest('SHA-256', bytes);
    return Array.from(new Uint8Array(result), b => b.toString(16).padStart(2, '0')).join('');
  }
  function equalBytes(a, b) {
    return a.length === b.length && a.every((v, i) => v === b[i]);
  }
  function safeParagraphOffsets(source, segments, bytes) {
    if (!global.marked || typeof global.marked.lexer !== 'function' || /\r(?!\n)|`|</.test(source)) return null;
    // Mirror the trusted renderer's math masking, without changing its source.
    // The token contains only letters/digits and cannot collide with source.
    let prefix = 'MATHBANKPROOFTOKEN';
    while (source.indexOf(prefix) !== -1) prefix += 'X';
    const spans = [], math = /\$\$[\s\S]+?\$\$|\$[^$\n]+?\$|\\\[[\s\S]+?\\\]|\\\([^\n]+?\\\)/g;
    const masked = source.replace(math, (hit, at) => {
      const replacement = prefix + spans.length + 'END';
      spans.push({start: at, end: at + hit.length, length: replacement.length});
      return replacement;
    });
    // Restrict accepted containers to complete, balanced standalone directives.
    // A question nested inside one is not mapped, even if the rendered DOM looks
    // plausible. Unknown or malformed colon syntax invalidates the document.
    const depths = new Map(); let depth = 0, offset = 0;
    for (const line of (source.match(/[^\n]*\n|[^\n]+$/g) || [])) {
      depths.set(offset, depth);
      if (/^:::\s*\{[^{}<>\n]*\}\s*$/.test(line.trimEnd())) depth++;
      else if (/^:::\s*$/.test(line.trimEnd())) { if (!depth) return null; depth--; }
      else if (/^\s*:::/.test(line)) return null;
      offset += encoder.encode(line).length;
    }
    if (depth) return null;
    const normalized = masked.replace(/\r\n/g, '\n');
    const tokens = global.marked.lexer(normalized);
    if (!Array.isArray(tokens) || tokens.map(t => t.raw).join('') !== normalized) return null;
    function forbidden(items) {
      return (items || []).some(t => t && (t.type === 'html' || t.type === 'code' ||
        t.type === 'codespan' || forbidden(t.tokens) ||
        (t.items || []).some(item => forbidden(item.tokens))));
    }
    if (forbidden(tokens)) return null;
    const paragraphs = new Set(); let position = 0;
    tokens.forEach(t => { if (t.type === 'paragraph') paragraphs.add(position); position += t.raw.length; });
    const eligible = new Set();
    for (const segment of segments) {
      if (segment.kind !== 'question' || depths.get(segment.byte_start) !== 0) continue;
      const before = new TextDecoder('utf-8', {fatal: true}).decode(bytes.subarray(0, segment.byte_start));
      const start = before.length;
      let transformed = start, inside = false;
      spans.forEach(span => {
        if (span.start < start && start < span.end) inside = true;
        if (span.end <= start) transformed += span.length - (span.end - span.start);
      });
      const normalizedStart = transformed - ((masked.slice(0, transformed).match(/\r\n/g) || []).length);
      if (!inside && paragraphs.has(normalizedStart) && LABEL.test(normalized.slice(normalizedStart))) eligible.add(segment.byte_start);
    }
    return eligible;
  }
  function fail(reason) { return {markers: [], reason: reason}; }

  async function attach(options) {
    try {
      const root = options && options.root, view = options && options.view;
      const render = options && options.renderDocument;
      if (!root || root.nodeType !== 1 || typeof render !== 'function' ||
          !global.DOMPurify || !global.DOMPurify.isSupported ||
          !global.crypto || !global.crypto.subtle || !view ||
          typeof view.source_text !== 'string' || !HEX.test(view.source_sha256 || '') ||
          !Array.isArray(view.segments) || view.segments.length > MAX_SEGMENTS)
        return fail('unsupported_environment_or_input');
      const bytes = encoder.encode(view.source_text);
      if (bytes.length > MAX_BYTES || await digest(bytes) !== view.source_sha256)
        return fail('source_revision_mismatch');
      const ids = new Set();
      let cursor = 0;
      for (const segment of view.segments) {
        if (!segment || typeof segment.raw !== 'string' || !ID.test(segment.block_id || '') ||
            ids.has(segment.block_id) || !HEX.test(segment.content_sha256 || '') ||
            !Number.isSafeInteger(segment.byte_start) || !Number.isSafeInteger(segment.byte_end) ||
            segment.byte_start !== cursor || segment.byte_end < cursor || segment.byte_end > bytes.length)
          return fail('invalid_partition');
        ids.add(segment.block_id);
        const raw = encoder.encode(segment.raw);
        if (!equalBytes(raw, bytes.subarray(cursor, segment.byte_end)) ||
            await digest(raw) !== segment.content_sha256) return fail('invalid_partition');
        cursor = segment.byte_end;
      }
      if (cursor !== bytes.length) return fail('invalid_partition');
      const eligible = safeParagraphOffsets(view.source_text, view.segments, bytes);
      if (!eligible) return fail('unsupported_structure');
      // Render the whole source, not fragments. Existing DOM must exactly match a
      // fresh rendering from the caller's trusted renderer, including KaTeX.
      const expected = document.createElement(root.tagName);
      render(expected, view.source_text);
      if (!root.isEqualNode(expected)) {
        // A root often has id/class attributes; compare its children, not wrapper.
        if (root.childNodes.length !== expected.childNodes.length ||
            Array.from(root.childNodes).some((node, i) => !node.isEqualNode(expected.childNodes[i])))
          return fail('render_mismatch');
      }
      const targets = [], used = new Set();
      for (const segment of view.segments) {
        if (segment.kind !== 'question') continue;
        const m = segment.raw.match(LABEL);
        if (!m || segment.label !== m[0] || !eligible.has(segment.byte_start) ||
            view.source_text.indexOf(m[0]) !== view.source_text.lastIndexOf(m[0])) continue;
        // Start of line alone is insufficient: Markdown can merge paragraphs.
        // Require a blank line or beginning-of-document before the byte offset.
        const before = new TextDecoder('utf-8', {fatal: true}).decode(bytes.subarray(0, segment.byte_start));
        if (before && !/(?:^|\n)\s*\n$/.test(before)) continue;
        const matches = Array.from(root.querySelectorAll('strong')).filter(el =>
          el.textContent === m[1] && el.parentElement && el.parentElement.tagName === 'P' &&
          el.parentElement.parentElement === root && el.parentElement.firstChild === el);
        if (matches.length !== 1 || used.has(matches[0].parentElement)) continue;
        used.add(matches[0].parentElement);
        targets.push({block_id: segment.block_id, paragraph: matches[0].parentElement});
      }
      // No untrusted content is interpolated into HTML or DOM attributes.
      const markers = targets.map(target => {
        const button = document.createElement('button');
        button.type = 'button'; button.disabled = true;
        button.className = 'finished-handout-range-marker';
        button.textContent = '标错题（暂不可用）';
        target.paragraph.parentNode.insertBefore(button, target.paragraph);
        return {block_id: target.block_id, button: button};
      });
      return {markers: markers, reason: markers.length ? 'located_read_only' : 'no_safe_location'};
    } catch (_) {
      return fail('unable_to_prove_location');
    }
  }
  global.FinishedHandoutRangeMarkers = Object.freeze({attach: attach});
})(window);
