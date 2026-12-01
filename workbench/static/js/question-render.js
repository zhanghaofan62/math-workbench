/**
 * question-render.js - 题目网页渲染唯一入口（模块一 / 模块二 / 模块六讲义页面共用）
 *
 * 这里集中三块原先分散在 api.js / editor.js / paper.js 的渲染代码：
 *   1. MathBankSafe：HTML 与图片路径的可信边界；
 *   2. preprocessFormulaForKaTeX / parseMarkdownWithMath：公式、\begin{choices} 选项栅格、
 *      tabular 表格、\fillin 等预处理；
 *   3. formatQuestionContentHtml / buildQuestionCardContent：模块二题卡的完整排版
 *      （题末配图按 figure_align / figure_size 放右侧或下方、多图自动居中）。
 * 讲义页面（指定题目 / 知识点打磨 / 备课台）直接调用同一套函数，不再维护第二套渲染。
 *
 * 加载顺序要求：katex → dompurify → 本文件 → api.js / editor.js / paper.js。
 *
 */

(function () {
  'use strict';

        const MathBankSafe = (() => {
            const RICH_HTML_CONFIG = Object.freeze({
                ALLOWED_TAGS: [
                    'div', 'span', 'p', 'br', 'strong', 'b', 'em', 'i',
                    'ul', 'ol', 'li', 'table', 'thead', 'tbody', 'tfoot',
                    'tr', 'th', 'td', 'img', 'sub', 'sup', 'code', 'pre', 'hr'
                ],
                ALLOWED_ATTR: [
                    'class', 'src', 'alt', 'title', 'colspan', 'rowspan',
                    'role', 'aria-label', 'aria-hidden',
                    'data-preferred-columns', 'data-choice-columns',
                    'data-safe-image-open', 'data-figure-align-qid'
                ],
                ALLOW_DATA_ATTR: false,
                ALLOW_ARIA_ATTR: true,
                KEEP_CONTENT: true,
                RETURN_TRUSTED_TYPE: false
            });
            function asString(value) {
                return value == null ? '' : String(value);
            }

            function escapeHtmlRaw(value) {
                return asString(value)
                    .replace(/&/g, '&amp;')
                    .replace(/</g, '&lt;')
                    .replace(/>/g, '&gt;')
                    .replace(/"/g, '&quot;')
                    .replace(/'/g, '&#039;');
            }

            function purify(value, config) {
                if (window.DOMPurify && typeof window.DOMPurify.sanitize === 'function') {
                    return String(window.DOMPurify.sanitize(asString(value), config));
                }
                // DOMPurify is bundled locally. If it ever fails to load, render
                // inert text instead of falling back to unsafe HTML.
                return escapeHtmlRaw(value);
            }

            function sanitizePlainText(value) {
                // Plain-text sinks (.value, .textContent, title) do not parse
                // HTML and therefore need no HTML sanitizer. Returning the exact
                // string also preserves mathematical comparison signs.
                return asString(value);
            }

            function escapeText(value) {
                // This helper is used while constructing HTML. Encode the raw
                // characters directly: parsing "plain text" as HTML first would
                // treat expressions such as x<y>z as tags and silently drop them.
                return escapeHtmlRaw(value);
            }

            function escapeAttribute(value) {
                return escapeText(value).replace(/\r?\n/g, ' ');
            }

            function safeClassList(value, fallback = '') {
                const tokens = sanitizePlainText(value).split(/\s+/).filter(Boolean);
                const safeTokens = tokens.filter((token) => /^[A-Za-z0-9_:\[\]()./%#-]+$/.test(token));
                return safeTokens.length > 0 ? safeTokens.join(' ') : fallback;
            }

            function safeImageUrl(value) {
                const raw = asString(value).trim();
                if (!raw || /[\u0000-\u001F\u007F\\]/.test(raw)) return '';

                try {
                    const url = new URL(raw, window.location.href);
                    if (url.origin !== window.location.origin) return '';
                    if (url.protocol !== 'http:' && url.protocol !== 'https:') return '';

                    const decodedPath = decodeURIComponent(url.pathname);
                    const allowedPrefix = decodedPath.startsWith('/static/uploads/')
                        || decodedPath.startsWith('/static/test_uploads/')
                        // PDF 识别审核页归档的配图（任务结束临时图会被清理，只能拷进归档目录）
                        || decodedPath.startsWith('/api/pdf-import-review/');
                    if (!allowedPrefix || decodedPath.split('/').includes('..')) return '';

                    // Only passive raster assets may be opened under the app's
                    // origin. In particular, never turn a legacy uploaded
                    // HTML/SVG file into a same-origin window via the preview
                    // click handler.
                    if (!/\.(?:png|jpe?g|gif|webp)$/i.test(decodedPath)) return '';

                    return url.pathname;
                } catch (error) {
                    return '';
                }
            }

            function sanitizeRichHtml(value) {
                const purified = purify(value, RICH_HTML_CONFIG);
                if (typeof document === 'undefined' || !document.createElement) {
                    return purified;
                }

                const template = document.createElement('template');
                template.innerHTML = purified;
                template.content.querySelectorAll('img').forEach((img) => {
                    const safeUrl = safeImageUrl(img.getAttribute('src'));
                    if (!safeUrl) {
                        img.remove();
                        return;
                    }
                    img.setAttribute('src', safeUrl);
                    img.setAttribute('loading', 'lazy');
                    img.setAttribute('decoding', 'async');
                });
                return template.innerHTML;
            }

            return Object.freeze({
                escapeText,
                escapeAttribute,
                sanitizePlainText,
                sanitizeRichHtml,
                safeImageUrl,
                safeClassList
            });
        })();
        window.MathBankSafe = MathBankSafe;

        function cleanChoiceStemParentheses(text) {
            if (!text) return "";
            text = text.trim();
            text = text.replace(/(?:<br\s*\/?>\s*)+$/i, '').trim();
            const pattern = /(?:[\s\xa0\u3000]*[\(（]\s*\$?\s*(?:\\quad|\\qquad|\\hspace\{.*?\}|[\s\xa0\u3000_])*?\s*\$?\s*[\)）]\s*\$?[\s\xa0\u3000]*)+$/;
            let cleaned = text.replace(pattern, '').replace(/\\paren\b/g, '').trim();
            cleaned = cleaned.replace(/(?:<br\s*\/?>\s*)+$/i, '').trim();

            const sanitizedDollars = cleaned.replace(/\\\$/g, '');
            const dollarCount = (sanitizedDollars.match(/\$/g) || []).length;
            if (dollarCount % 2 !== 0) {
                cleaned += '$';
            }

            return cleaned;
        }
        window.cleanChoiceStemParentheses = cleanChoiceStemParentheses;

        function transformFillinMacro(clean) {
            if (!clean) return "";
            return clean.replace(/(\$?)\\fillin(?:\[([^\]]*?)\])?(?:\[([^\]]*?)\])?(\$?)/g, function(match, preDollar, p1, p2, postDollar, offset, fullString) {
                // 计算当前 \fillin 之前未转义 $ 的数量
                const preString = fullString.substring(0, offset).replace(/\\\$/g, '');
                const dollarsBefore = (preString.match(/\$/g) || []).length;
                const isInsideMath = (dollarsBefore % 2 !== 0) || (preDollar === '$');
                
                function isLengthStr(str) {
                    return /^\s*\d+(?:\.\d+)?\s*(?:cm|mm|in|pt|pc|em|ex)\s*$/i.test(str || '');
                }

                let innerTex = '\\underline{\\hspace{1.5cm}}';
                if (p1 !== undefined && p2 !== undefined) {
                    const len = isLengthStr(p1) ? p1 : '1.5cm';
                    innerTex = '\\underline{\\hspace{' + len + '}' + p2 + '\\hspace{' + len + '}}';
                } else if (p1 !== undefined) {
                    if (isLengthStr(p1)) {
                        innerTex = '\\underline{\\hspace{' + p1 + '}}';
                    } else {
                        innerTex = '\\underline{\\quad ' + p1 + ' \\quad}';
                    }
                }

                // 检查从当前位置往后，本行内是否还有未转义的 $
                const postString = fullString.substring(offset + match.length).replace(/\\\$/g, '');
                const nextDollarIdx = postString.indexOf('$');
                const nextNewlineIdx = postString.indexOf('\n');
                const hasClosingDollarInLine = (nextDollarIdx !== -1 && (nextNewlineIdx === -1 || nextDollarIdx < nextNewlineIdx));

                if (isInsideMath) {
                    if (postDollar === '$') {
                        // 紧跟 postDollar 为 $ 时必须将闭合 $ 重新补回，绝对不能将其吞掉
                        return innerTex + '$';
                    } else if (hasClosingDollarInLine) {
                        return innerTex;
                    } else {
                        // 句末漏写闭合 $ 时自动补齐闭合
                        return innerTex + '$';
                    }
                } else {
                    // 正文里的 \fillin：必须**自己成对**输出 $...$。
                    // 曾经的写法是「后面紧跟着 $ 就只补开头的 $」，想让后面的 $ 充当
                    // 闭合符——但那个 $ 其实是**下一个公式的开头**，于是
                    // `∴∠\fillin $=\angle$ \fillin．` 会连锁错配成
                    // `$\underline..$=\angle$ $\underline..`，KaTeX 把后半段当纯文本，
                    // 屏幕上就露出 `\angle\underline{\hspace{1.5cm}}CD\parallel EF$．`
                    // （2026-11-17 模块七作业页实测）。
                    // 真正要防的只是「两个 $ 贴在一起变成 $$（行间公式）」，
                    // 所以紧邻时补一个空格即可。
                    if (postDollar === '$') {
                        // `\fillin$^\circ$`：紧贴的 $ 确实是那个公式的开头，
                        // 借它当闭合符（`$\underline{..}^\circ$`）才是原意。
                        return '$' + innerTex;
                    }
                    // 中间隔了空格的 `\fillin $…$`：那个 $ 是**下一个公式**的开头，
                    // 不能拿来闭合本填空，必须自己成对。
                    return '$' + innerTex + '$';
                }
            });
        }

        function transformExamZhParenForPreview(text) {
            if (!text) return "";
            return text.replace(/\\paren\b/g, '<span class="exam-zh-paren-preview" role="img" aria-label="选择题作答括号">（&nbsp;&nbsp;）</span>');
        }

        function normalizeInlineDisplayMath(text) {
            if (!text) return "";

            function isEscaped(index) {
                let slashCount = 0;
                for (let cursor = index - 1; cursor >= 0 && text[cursor] === "\\"; cursor -= 1) {
                    slashCount += 1;
                }
                return slashCount % 2 === 1;
            }

            function findUnescaped(needle, start) {
                let found = text.indexOf(needle, start);
                while (found !== -1 && (
                    isEscaped(found)
                    || (needle === "$$" && (
                        (found > 0 && text[found - 1] === "$")
                        || (found + 2 < text.length && text[found + 2] === "$")
                    ))
                )) {
                    found = text.indexOf(needle, found + needle.length);
                }
                return found;
            }

            function lineStart(index) {
                return Math.max(text.lastIndexOf("\n", index - 1), text.lastIndexOf("\r", index - 1)) + 1;
            }

            function lineEnd(index) {
                const nextLf = text.indexOf("\n", index);
                const nextCr = text.indexOf("\r", index);
                if (nextLf === -1) return nextCr === -1 ? text.length : nextCr;
                if (nextCr === -1) return nextLf;
                return Math.min(nextLf, nextCr);
            }

            let output = "";
            let lastOutputChar = "";
            function appendOutput(value) {
                if (value) {
                    output += value;
                    lastOutputChar = value[value.length - 1];
                }
            }
            let cursor = 0;
            while (cursor < text.length) {
                const opening = findUnescaped("$$", cursor);
                if (opening === -1) {
                    appendOutput(text.slice(cursor));
                    break;
                }
                const closing = findUnescaped("$$", opening + 2);
                if (closing === -1) {
                    appendOutput(text.slice(cursor));
                    break;
                }

                const body = text.slice(opening + 2, closing);
                const singleLine = body.indexOf("\n") === -1 && body.indexOf("\r") === -1;
                let containsSingleDollar = false;
                for (let index = 0; index < body.length; index += 1) {
                    if (body[index] === "$" && !isEscaped(opening + 2 + index)) {
                        containsSingleDollar = true;
                        break;
                    }
                }
                const before = text.slice(lineStart(opening), opening);
                const after = text.slice(closing + 2, lineEnd(closing + 2));
                const standalone = /^\s*$/.test(before) && /^\s*$/.test(after);

                const prefix = text.slice(cursor, opening);
                appendOutput(prefix);
                if (containsSingleDollar) {
                    appendOutput(text.slice(opening));
                    break;
                }
                if (singleLine && !standalone) {
                    if (lastOutputChar === "$") appendOutput(" ");
                    appendOutput("$" + body + "$");
                } else {
                    appendOutput(text.slice(opening, closing + 2));
                }
                cursor = closing + 2;
            }
            return output;
        }

        // 去掉公式里多包的一层花括号：${\begin{cases}…\end{cases}$ → $\begin{cases}…\end{cases}$。
        // KaTeX 的 auto-render 按花括号深度找结束的 $，多出来的 { 让它永远找不到终止符，
        // 于是一整块（含后面所有本来正常的公式）都原样吐成源码（2026-11-28 备课台详解事故，
        // 全库 31 处，都是学科网 / Word 导入把 cases 环境多套了一层「组」）。
        // 只在「删掉这个 { 之后括号正好配平」时动手，正常公式不碰。
        function mathBraceBalance(source) {
            let depth = 0;
            for (let index = 0; index < source.length; index += 1) {
                const char = source.charAt(index);
                if (char === '\\') { index += 1; continue; }
                if (char === '{') depth += 1;
                else if (char === '}') depth -= 1;
            }
            return depth;
        }

        function dropStrayMathBrace(body) {
            if (mathBraceBalance(body) === 0) return body;
            if (body.charAt(0) === '{' && mathBraceBalance(body.slice(1)) === 0) return body.slice(1);
            const candidate = body.replace(/\{(?=\s*\\begin\{)/g, '');
            if (candidate !== body && mathBraceBalance(candidate) === 0) return candidate;
            return body;
        }

        function repairStrayMathBrace(text) {
            if (!text || text.indexOf('$') === -1) return text;
            return text.replace(/\$\$([\s\S]*?)\$\$|\$([^$]*?)\$/g, function (match, displayBody, inlineBody) {
                const isDisplay = typeof displayBody === 'string';
                const body = isDisplay ? displayBody : inlineBody;
                const fixed = dropStrayMathBrace(body);
                if (fixed === body) return match;
                const delimiter = isDisplay ? '$$' : '$';
                return delimiter + fixed + delimiter;
            });
        }

        function preprocessFormulaForKaTeX(text) {
            if (!text) return "";
            text = normalizeInlineDisplayMath(text);
            text = repairStrayMathBrace(text);

            // Clean up any historical \vphantom{...} or \strut from underline text to prevent KaTeX rendering artifact letters
            let clean = text.replace(/\\vphantom\s*\{\s*[^}]*?\}/g, '')
                            .replace(/\\strut\b/g, '');

            // Auto-heal punctuation inside math environment between \fillin and closing dollar (e.g. $ \fillin, $ -> $ \fillin $,) using safe replacer function
            clean = clean.replace(/(\$[^$]*?\\fillin)\s*([。，,；;！？!?\.]+)\s*\$/g, function(match, p1, p2) {
                return p1 + '$' + p2;
            });

            // Transform exam-zh \fillin macro into KaTeX compatible \underline with math environment awareness
            clean = transformFillinMacro(clean);

            // Safely escape raw < and > inside math environments to \lt and \gt without lookbehind regex for maximum browser compatibility
            clean = clean.replace(/\$([^\$]+?)\$/g, function(match, inner) {
                let safeInner = inner.replace(/\\</g, '@@ESCAPED_LESS@@')
                                     .replace(/</g, '\\lt ')
                                     .replace(/@@ESCAPED_LESS@@/g, '\\<')
                                     .replace(/\\>/g, '@@ESCAPED_GREAT@@')
                                     .replace(/>/g, '\\gt ')
                                     .replace(/@@ESCAPED_GREAT@@/g, '\\>');
                return '$' + safeInner + '$';
            });

            // Clean up illegal nesting like \underline{\quad $\mathbf{14}$ \quad} in KaTeX
            clean = clean.replace(/(\\underline\s*\{[^}]*?)\$([^$]+?)\$([^}]*?\})/g, function(match, p1, p2, p3) {
                return '$' + p1 + p2 + p3 + '$';
            });
            
            // If \underline{\hspace{...}} is directly exposed outside math environments, wrap it inside '$...$' so KaTeX scanner can parse it!
            clean = clean.replace(/(\$?)\\underline\s*\{\s*\\hspace\s*\{([^}]+?)\}\s*\}(\$?)/g, function(match, p1, p2, p3, offset, fullString) {
                const preString = fullString.substring(0, offset).replace(/\\\$/g, '');
                const dollarsBefore = (preString.match(/\$/g) || []).length;
                if (dollarsBefore % 2 !== 0 || p1 === '$' || p3 === '$') {
                    return match;
                }
                return '$\\underline{\\hspace{' + p2 + '}}$';
            });
            
            // Protect math blocks to avoid replacing spacing commands inside math environments
            const placeholders = [];
            let placeholderCounter = 0;
            
            function savePlaceholder(match) {
                const placeholder = `@@MATH_PLACEHOLDER_${placeholderCounter++}@@`;
                placeholders.push({ placeholder, original: match });
                return placeholder;
            }
            
            let tempText = clean;
            tempText = tempText.replace(/\$\$([\s\S]*?)\$\$/g, savePlaceholder)
                               .replace(/\\\[([\s\S]*?)\\\]/g, savePlaceholder)
                               .replace(/\\\(([\s\S]*?)\\\)/g, savePlaceholder)
                               .replace(/\$([^\$]+?)\$/g, savePlaceholder);
            
            // Auto-heal exposed LaTeX math environments (e.g. \begin{cases}...\end{cases}) that lack $...$ wrapper
            tempText = tempText.replace(/\\begin\{(cases|aligned|matrix|pmatrix|bmatrix|array|equation|gather)\}([\s\S]*?)\\end\{\1\}/g, function(match) {
                return savePlaceholder('$' + match.trim() + '$');
            });
            
            // Strip HTML tags from non-math parts
            tempText = tempText.replace(/<[^>]*>/g, '');

            // exam-zh defines \paren outside math mode, while KaTeX does not.
            // Convert only the protected-and-sanitized text portion into the
            // same empty answer parentheses used by the A4 paper preview.
            tempText = transformExamZhParenForPreview(tempText);
            
            // Process LaTeX lists & environments outside math blocks
            tempText = tempText.replace(/\\\\\s*\\begin\{/g, '\\begin{')
                               .replace(/\\begin\{([^}]+?)\}\s*\\\\/g, '\\begin{$1}')
                               .replace(/\\\\\s*\\end\{/g, '\\end{')
                               .replace(/\\end\{([^}]+?)\}\s*\\\\/g, '\\end{$1}')
                               .replace(/\\\\\s*\\item/g, '\\item')
                               .replace(/\\item\s*\\\\/g, '\\item');

            // Process choices environment (exam-zh-choices)
            tempText = tempText.replace(/\\begin\{choices\}([\s\S]*?)\\end\{choices\}/g, function(match, inner) {
                const items = inner.split(/\\item/).map(item => item.trim()).filter(item => item.length > 0);
                const labels = ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H'];
                let maxLen = 0;
                items.forEach(item => {
                    const approxText = item.replace(/@@MATH_PLACEHOLDER_\d+@@/g, '********');
                    if (approxText.length > maxLen) {
                        maxLen = approxText.length;
                    }
                });

                let gridCols = "grid-cols-4";
                if (maxLen > 24) {
                    gridCols = "grid-cols-1";
                } else if (maxLen > 10) {
                    gridCols = "grid-cols-2";
                }

                const preferredColumns = gridCols === 'grid-cols-1' ? 1 : (gridCols === 'grid-cols-2' ? 2 : 4);
                let html = `<div class="grid ${gridCols} gap-2 my-2 select-none choices-grid items-baseline" data-preferred-columns="${preferredColumns}">`;
                items.forEach((item, idx) => {
                    const label = labels[idx] || (idx + 1);
                    let cleanItem = item;
                    // Auto-wrap LaTeX math macros (e.g. \dfrac{5}{2}) in choices option if missing $
                    if (/\\(dfrac|frac|sqrt|cdot|times|pm|le|ge|ne|in|vec|mathbf|mathrm|text|alpha|beta|gamma|delta|theta|pi|varphi|omega)\b/.test(cleanItem) && !/\$/.test(cleanItem)) {
                        cleanItem = '$' + cleanItem + '$';
                    }
                    // The A/B/C/D label must inherit the surrounding text color.
                    // This markup is reused in dark question cards, student
                    // previews and the white A4 sheet; a hard-coded light-theme
                    // color would disappear on the dark background.
                    html += `<div class="choices-item flex items-baseline"><span class="choices-label font-bold mr-1.5 shrink-0">${label}.</span><span class="choices-content flex-1 [&>p]:m-0 [&>p]:inline">${cleanItem}</span></div>`;
                });
                html += '</div>';
                return html;
            });

            function splitLatexTableParts(source, mode) {
                const parts = [];
                let current = "";
                let braceDepth = 0;
                for (let i = 0; i < source.length; i++) {
                    const ch = source[i];
                    const next = source[i + 1];
                    if (ch === "\\") {
                        if (mode === "rows" && braceDepth === 0 && next === "\\") {
                            parts.push(current);
                            current = "";
                            i++;
                            continue;
                        }
                        if (mode === "rows" && braceDepth === 0 && source.slice(i, i + 3) === "\\cr") {
                            parts.push(current);
                            current = "";
                            i += 2;
                            continue;
                        }
                        current += ch;
                        if (i + 1 < source.length) {
                            current += source[i + 1];
                            i++;
                        }
                        continue;
                    }
                    if (ch === "{") braceDepth++;
                    else if (ch === "}" && braceDepth > 0) braceDepth--;
                    if (mode === "cells" && ch === "&" && braceDepth === 0) {
                        parts.push(current);
                        current = "";
                    } else {
                        current += ch;
                    }
                }
                parts.push(current);
                return parts;
            }

            function readLatexGroup(source, startIndex) {
                if (source[startIndex] !== "{") return null;
                let depth = 0;
                for (let i = startIndex; i < source.length; i++) {
                    if (source[i] === "\\" && i + 1 < source.length) {
                        i++;
                        continue;
                    }
                    if (source[i] === "{") depth++;
                    else if (source[i] === "}") {
                        depth--;
                        if (depth === 0) {
                            return { value: source.slice(startIndex + 1, i), end: i + 1 };
                        }
                    }
                }
                return null;
            }

            function parseLeadingLatexCommand(source, command, groupCount) {
                const trimmed = source.trim();
                const prefix = "\\" + command;
                if (!trimmed.startsWith(prefix)) return null;
                let cursor = prefix.length;
                const groups = [];
                for (let i = 0; i < groupCount; i++) {
                    while (/\s/.test(trimmed[cursor] || "")) cursor++;
                    const group = readLatexGroup(trimmed, cursor);
                    if (!group) return null;
                    groups.push(group.value);
                    cursor = group.end;
                }
                return { groups: groups, remainder: trimmed.slice(cursor).trim() };
            }

            function unescapeTableCellForHtml(value) {
                return value.replace(/\\textbackslash\{\}/g, "&#92;")
                            .replace(/\\textdollar\{\}/g, "$")
                            .replace(/\\textasciicircum\{\}/g, "^")
                            .replace(/\\textasciitilde\{\}/g, "~")
                            .replace(/\\&/g, "&amp;")
                            .replace(/\\%/g, "%")
                            .replace(/\\#/g, "#")
                            .replace(/\\_/g, "_")
                            .replace(/\\\{/g, "{")
                            .replace(/\\\}/g, "}");
            }

            // Process tabular environments with brace-aware cell splitting and
            // native colspan/rowspan support for Word merged cells.
            tempText = tempText.replace(/\\begin\{tabular\*?\}\s*\{([^}]*?)\}([\s\S]*?)\\end\{tabular\*?\}/g, function(match, colSpec, inner) {
                const alignList = [];
                let colIdx = 0;
                for (let i = 0; i < colSpec.length; i++) {
                    const ch = colSpec[i].toLowerCase();
                    if (ch === "l" || ch === "c" || ch === "r" || ch === "p" || ch === "m") {
                        alignList[colIdx] = ch === "l" ? "text-left" : (ch === "r" ? "text-right" : "text-center");
                        colIdx++;
                    }
                }

                const normalizedInner = inner.replace(/\\\\\[[^\]]*?\]/g, "\\\\");
                const rawRows = splitLatexTableParts(normalizedInner, "rows");
                let activeRowspans = [];
                let html = '<div class="overflow-x-auto my-3 max-w-full text-center select-none"><table class="inline-table mx-auto text-xs text-slate-700 dark:text-slate-200 border-collapse border border-slate-300 dark:border-slate-600 bg-slate-50/60 dark:bg-slate-800/40 rounded-lg shadow-sm"><tbody>';

                rawRows.forEach((rowStr) => {
                    const trimmed = rowStr.trim();
                    if (!trimmed) return;

                    const isTopRule = /\\toprule/.test(trimmed);
                    const isMidRule = /\\midrule/.test(trimmed);
                    const isBottomRule = /\\bottomrule/.test(trimmed);
                    const cleanRow = trimmed.replace(/\\(?:hline|toprule|midrule|bottomrule)\b/g, "")
                                            .replace(/\\cline\s*\{[^}]*?\}/g, "")
                                            .trim();
                    if (!cleanRow) return;

                    let rowClass = "border-b border-slate-300 dark:border-slate-700 hover:bg-slate-100/40 dark:hover:bg-slate-700/30 transition-colors";
                    if (isTopRule) rowClass += " border-t-2 border-t-slate-800 dark:border-t-slate-200";
                    if (isMidRule) rowClass += " border-b-2 border-b-slate-600 dark:border-b-slate-400";
                    if (isBottomRule) rowClass += " border-b-2 border-b-slate-800 dark:border-b-slate-200";

                    html += '<tr class="' + rowClass + '">';
                    const rawCells = splitLatexTableParts(cleanRow, "cells");
                    const nextActiveRowspans = activeRowspans.map((count) => Math.max(0, count - 1));
                    let currentCol = 0;

                    rawCells.forEach((cellStr) => {
                        let cell = cellStr.trim();
                        let colspan = 1;
                        let rowspan = 1;
                        let alignClass = alignList[currentCol] || "text-center";

                        const multicolumn = parseLeadingLatexCommand(cell, "multicolumn", 3);
                        if (multicolumn) {
                            colspan = parseInt(multicolumn.groups[0], 10) || 1;
                            const spec = multicolumn.groups[1].toLowerCase();
                            if (spec.includes("l")) alignClass = "text-left";
                            else if (spec.includes("r")) alignClass = "text-right";
                            else alignClass = "text-center";
                            cell = (multicolumn.groups[2] + multicolumn.remainder).trim();
                        }

                        const multirow = parseLeadingLatexCommand(cell, "multirow", 3);
                        if (multirow) {
                            rowspan = parseInt(multirow.groups[0], 10) || 1;
                            cell = (multirow.groups[2] + multirow.remainder).trim();
                        }

                        let coveredByPriorRow = true;
                        for (let offset = 0; offset < colspan; offset++) {
                            if (!(activeRowspans[currentCol + offset] > 0)) {
                                coveredByPriorRow = false;
                                break;
                            }
                        }
                        if (!cell && coveredByPriorRow) {
                            currentCol += colspan;
                            return;
                        }

                        if (rowspan > 1) {
                            for (let offset = 0; offset < colspan; offset++) {
                                nextActiveRowspans[currentCol + offset] = rowspan - 1;
                            }
                        }

                        cell = unescapeTableCellForHtml(cell);
                        const borderClass = "border border-slate-300 dark:border-slate-700";
                        const rowspanAttr = rowspan > 1 ? ' rowspan="' + rowspan + '"' : "";
                        html += '<td colspan="' + colspan + '"' + rowspanAttr + ' class="px-3 py-1.5 ' + borderClass + ' ' + alignClass + ' font-normal align-middle">' + cell + '</td>';
                        currentCol += colspan;
                    });

                    activeRowspans = nextActiveRowspans;
                    html += '</tr>';
                });

                html += '</tbody></table></div>';
                return html;
            });

            tempText = tempText.replace(/\\begin\{center\}/g, '<div class="text-center my-1">')
                               .replace(/\\end\{center\}/g, '</div>')
                               .replace(/\\item\s*\[([^\]]+?)\]/g, '</li><li class="my-0.5 list-none -ml-4">$1 ')
                               .replace(/\\item/g, '</li><li class="my-0.5">')
                               .replace(/\\begin\{itemize\}/g, '<ul class="list-disc pl-4 my-1">')
                               .replace(/\\begin\{enumerate\}/g, '<ol class="list-decimal pl-4 my-1">')
                               .replace(/\\end\{itemize\}/g, '</li></ul>')
                               .replace(/\\end\{enumerate\}/g, '</li></ol>')
                               .replace(/<ul class="list-disc pl-4 my-1">\s*<\/li>/g, '<ul class="list-disc pl-4 my-1">')
                               .replace(/<ol class="list-decimal pl-4 my-1">\s*<\/li>/g, '<ol class="list-decimal pl-4 my-1">');

            // Word-imported text styles are outside math mode; math blocks are
            // protected above and restored unchanged below.  Keep the whole
            // family in sync with the /image-review preview (see
            // upgradeInlineLatexCommands there): \text and \textrm are just as
            // common as \textit in OMML conversions.
            tempText = tempText.replace(/\\textbf\s*\{([^{}]*?)\}/g, '<strong>$1</strong>')
                               .replace(/\\(?:textit|emph)\s*\{([^{}]*?)\}/g, '<em>$1</em>')
                               .replace(/\\(?:text|textrm|textsf|texttt|textnormal)\s*\{([^{}]*?)\}/g, '$1');

            // Replace spacing commands outside math blocks with non-breaking spaces for a clean sidebar preview
            tempText = tempText.replace(/\\\\qquad/g, '&nbsp;&nbsp;&nbsp;&nbsp;')
                               .replace(/\\\\quad/g, '&nbsp;&nbsp;')
                               .replace(/\\qquad/g, '&nbsp;&nbsp;&nbsp;&nbsp;')
                               .replace(/\\quad/g, '&nbsp;&nbsp;');
                               
            // Replace LaTeX line breaks with HTML br tags outside math environments
            tempText = tempText.replace(/\\\\/g, '<br>');
            
            // 小问分行自愈：单回车或标点后紧跟小问编号 (如 \n(1), \n(2), \n(i), \n（1）) 自动升格为段落换行 <br><br>
            tempText = tempText.replace(/(?:\r?\n|\s+|[。；;!！\.]\s*)([(（]?(?:[1-9]|10|[ivxIVX]+|[①②③④⑤⑥⑦⑧⑨⑩])[)）\.]|\([1-9]\)|（[1-9]）|\([ivxIVX]+\)|（[ivxIVX]+）)(?=\s*[\u4e00-\u9fa5a-zA-Z\$])/g, '<br><br>$1 ');

            // 严格遵循 LaTeX 标准规范：双回车 (\n\n+) 代表起新段落 (<br><br>)；单回车 (\n) 仅视为空格，不产生硬换行；显式 \\\\ 代表强制换行 (<br>)
            tempText = tempText.replace(/\r\n/g, '\n')
                               .replace(/\n\n+/g, '<br><br>')
                               .replace(/\n/g, ' ');
                               
            // 转换 Markdown 题目插图与配图语法 ![](/static/uploads/xxx.png) 为精美自适应预览图
            tempText = tempText.replace(/!\[(.*?)\]\(([^)]+)\)/g, function(match, alt, src) {
                const safeSrc = window.MathBankSafe.safeImageUrl(src);
                if (!safeSrc) return '';
                const safeAlt = window.MathBankSafe.escapeAttribute(alt || '题目配图');
                return `<div class="my-2.5 text-center"><img src="${window.MathBankSafe.escapeAttribute(safeSrc)}" alt="${safeAlt}" class="max-w-[220px] max-h-[180px] object-contain rounded-lg border border-slate-200 shadow-sm inline-block cursor-zoom-in hover:shadow-sm hover:scale-[1.02] transition-all" data-safe-image-open="true" title="点击在新标签页查看高清原图"></div>`;
            });
                               
            // Restore math blocks with HTML escaping
            function escapeHtml(str) {
                return str.replace(/&/g, '&amp;')
                          .replace(/</g, '&lt;')
                          .replace(/>/g, '&gt;');
            }

            // Adjacent inline math such as $a$$b$$c$ can make a later
            // placeholder contain an earlier one. Restore in LIFO order so
            // the outer placeholder is expanded before its nested token.
            placeholders.slice().reverse().forEach(({ placeholder, original }) => {
                tempText = tempText.replace(placeholder, () => escapeHtml(original));
            });
            
            return tempText;
        }
        window.preprocessFormulaForKaTeX = preprocessFormulaForKaTeX;
            
        function parseMarkdownWithMath(text) {
            if (!text) return "";
            return window.MathBankSafe.sanitizeRichHtml(preprocessFormulaForKaTeX(text));
        }
        window.parseMarkdownWithMath = parseMarkdownWithMath;

    function shouldPreserveInlinePaperImages(raw) {
        const source = String(raw || '');
        const imagePattern = /!\[.*?\]\(([^)]+)\)/g;
        const matches = [...source.matchAll(imagePattern)];
        if (matches.length === 0) return false;

        // A trailing image (or a trailing cluster of images) is the legacy
        // detachable figure layout controlled by figure_align.  As soon as
        // authored content continues after the first image, the image is an
        // inline document anchor.  This includes images inside tabular cells,
        // between sub-questions, and before captions or explanatory text.
        const firstImageIndex = matches[0].index || 0;
        const trailingContent = source.slice(firstImageIndex)
            .replace(imagePattern, '')
            .trim();
        return trailingContent.length > 0;
    }

    const FIGURE_SIZE_VALUES = ['auto', 'small', 'medium', 'large'];
    const FIGURE_SIZE_LABELS = {
        auto: '自动',
        small: '小',
        medium: '中',
        large: '大'
    };

    function normalizeFigureSize(value) {
        return FIGURE_SIZE_VALUES.includes(value) ? value : 'auto';
    }

    function getQuestionFigSize(q) {
        return normalizeFigureSize(q && q.figure_size);
    }

    function getFigureDimensions(figSize, figAlign, imageCount) {
        const count = Math.max(1, parseInt(imageCount, 10) || 1);
        if (figAlign === 'right') {
            return count > 1
                ? { maxWidth: 125, maxHeight: 115 }
                : { maxWidth: 155, maxHeight: 135 };
        }

        const size = normalizeFigureSize(figSize);
        if (size === 'medium') return { maxWidth: 320, maxHeight: 240 };
        if (size === 'large') return { maxWidth: 420, maxHeight: 300 };
        if (size === 'auto' && count > 1) return { maxWidth: 150, maxHeight: 140 };
        return { maxWidth: 200, maxHeight: 170 };
    }

    function getDetachedFigureMetrics(raw, figAlign, figSize) {
        const source = String(raw || '');
        if (shouldPreserveInlinePaperImages(source)) {
            return {
                count: 0,
                effectiveAlign: figAlign || 'right',
                maxWidth: 0,
                maxHeight: 0,
                blockHeight: 0
            };
        }

        const sources = [];
        const imagePattern = /!\[.*?\]\(([^)]+)\)/g;
        let match;
        while ((match = imagePattern.exec(source)) !== null) {
            const value = String(match[1] || '').trim();
            if (value && !sources.includes(value)) sources.push(value);
        }
        const count = sources.length;
        const effectiveAlign = count > 1 && figAlign === 'right'
            ? 'center'
            : (figAlign || 'right');
        if (count === 0) {
            return { count, effectiveAlign, maxWidth: 0, maxHeight: 0, blockHeight: 0 };
        }

        let dimensions = getFigureDimensions(figSize, effectiveAlign, count);
        if (normalizeFigureSize(figSize) === 'auto' && count === 1 && effectiveAlign !== 'right') {
            // Natural dimensions are not available until the image loads. Reserve
            // the wide-image ceiling up front so pagination and solution space
            // cannot clip a late auto expansion from 200px to 420px.
            dimensions = { maxWidth: 420, maxHeight: 300 };
        }
        if (effectiveAlign === 'right') {
            return {
                count,
                effectiveAlign,
                ...dimensions,
                blockHeight: Math.max(0, dimensions.maxHeight - 70)
            };
        }

        // The A4 body is about 714px wide. Estimate wrapped rows conservatively
        // so larger figures do not get grouped onto a page that will clip them.
        const columns = Math.max(1, Math.floor(700 / (dimensions.maxWidth + 8)));
        const rows = Math.ceil(count / columns);
        return {
            count,
            effectiveAlign,
            ...dimensions,
            blockHeight: rows * dimensions.maxHeight + Math.max(0, rows - 1) * 8 + 30
        };
    }

    function figureImageStyle(dimensions) {
        return `max-width: min(100%, ${dimensions.maxWidth}px); max-height: ${dimensions.maxHeight}px; width: auto; height: auto;`;
    }

    function applyAutoFigureImageSize(image) {
        if (!image || image.dataset.figureSize !== 'auto') return;
        if (image.dataset.figureAlign === 'right' || image.dataset.figureImageCount !== '1') return;
        if (!(image.naturalWidth > 0) || !(image.naturalHeight > 0)) return;

        const isWide = image.naturalWidth / image.naturalHeight >= 1.6;
        const dimensions = isWide
            ? { maxWidth: 420, maxHeight: 300 }
            : { maxWidth: 200, maxHeight: 170 };
        image.style.maxWidth = `min(100%, ${dimensions.maxWidth}px)`;
        image.style.maxHeight = `${dimensions.maxHeight}px`;
        image.dataset.figureAutoResolved = isWide ? 'wide' : 'standard';
    }

    function initializeAutoFigureSizing(scope) {
        if (!scope || !scope.querySelectorAll) return;
        scope.querySelectorAll('img[data-figure-size="auto"]').forEach(image => {
            if (image.complete) {
                applyAutoFigureImageSize(image);
                return;
            }
            if (image.dataset.figureAutoListening === 'true') return;
            image.dataset.figureAutoListening = 'true';
            image.addEventListener('load', () => applyAutoFigureImageSize(image), { once: true });
        });
    }

    function formatQuestionContentHtml(raw, qid = null, figAlign = 'right', embedInSolSpace = false, showControls = true, figSize = 'auto') {
        if (!raw) return embedInSolSpace ? { stemHtml: '', imgHtml: null } : '';
        let html = String(raw).trim();
        figAlign = figAlign || 'right';
        figSize = normalizeFigureSize(figSize);

        if (typeof window.cleanChoiceStemParentheses === 'function' && (html.includes('choices') || html.match(/^\s*[-*]?\s*[A-D][\.、\s]/m))) {
            if (html.includes('\\begin{choices}')) {
                const parts = html.split('\\begin{choices}');
                parts[0] = window.cleanChoiceStemParentheses(parts[0]);
                html = parts[0] + '\\begin{choices}' + parts[1];
            } else {
                html = window.cleanChoiceStemParentheses(html);
            }
        }

        if (shouldPreserveInlinePaperImages(html)) {
            const inlineHtml = typeof window.parseMarkdownWithMath === 'function'
                ? window.parseMarkdownWithMath(html)
                : window.MathBankSafe.sanitizeRichHtml(html);
            if (embedInSolSpace) {
                return {
                    stemHtml: `<div>${inlineHtml}</div>`,
                    imgHtml: null,
                    figAlign: figAlign
                };
            }
            return inlineHtml;
        }

        // 1. Extract ALL Markdown image syntaxes ![](/static/uploads/xxx.png) BEFORE KaTeX processing
        const imgSrcList = [];
        const imgMatches = [...html.matchAll(/!\[.*?\]\(([^)]+)\)/g)];
        imgMatches.forEach(m => {
            const safeSrc = window.MathBankSafe.safeImageUrl(m[1]);
            if (safeSrc && !imgSrcList.includes(safeSrc)) imgSrcList.push(safeSrc);
        });
        html = html.replace(/!\[.*?\]\(([^)]+)\)/g, '').trim();
        
        // 2. Process LaTeX formulas, \underline, choices environment & LaTeX standard paragraphs via preprocessFormulaForKaTeX
        if (typeof window.parseMarkdownWithMath === 'function') {
            html = window.parseMarkdownWithMath(html);
        } else {
            html = window.MathBankSafe.sanitizeRichHtml(html);
        }

        const stemText = html;

        if (imgSrcList.length > 0) {
            // 如果存在多张插图且原设定为右侧，默认自动优化调整为下方居中 (center) 展示
            const effectiveAlign = (imgSrcList.length > 1 && figAlign === 'right') ? 'center' : (figAlign || 'right');
            const alignLabelMap = {
                'right': '题干右侧',
                'bottom_left': '下方居左',
                'center': '下方居中',
                'bottom_right': '下方居右'
            };
            const currentLabel = alignLabelMap[effectiveAlign] || '下方居中';
            const currentSizeLabel = FIGURE_SIZE_LABELS[figSize] || FIGURE_SIZE_LABELS.auto;
            const iconClass = effectiveAlign === 'center'
                ? 'fa-align-center'
                : (effectiveAlign === 'bottom_left' ? 'fa-align-left' : 'fa-align-right');
            const qidAttr = parseInt(qid, 10) || 0;
            const countTag = imgSrcList.length > 1 ? ` (${imgSrcList.length}图)` : '';
            const dimensions = getFigureDimensions(figSize, effectiveAlign, imgSrcList.length);
            const imageStyle = figureImageStyle(dimensions);
            const sizingAttrs = `data-figure-size="${figSize}" data-figure-align="${effectiveAlign}" data-figure-image-count="${imgSrcList.length}"`;

            const imgClass = showControls 
                ? 'paper-figure-image max-w-full object-contain rounded-lg border border-slate-200 shadow-sm cursor-pointer hover:ring-2 hover:ring-brand-500 hover:scale-[1.02] transition-all inline-block'
                : 'paper-figure-image max-w-full object-contain rounded-lg border border-slate-200 shadow-sm inline-block';

            const imgsHtml = imgSrcList.map((src, idx) => {
                const controlAttrs = showControls
                    ? `data-figure-align-qid="${qidAttr}" title="点击或右击可切换插图排版位置 (图${idx + 1} 当前: ${currentLabel})"`
                    : '';
                return `<img src="${window.MathBankSafe.escapeAttribute(src)}" alt="题目配图 ${idx + 1}" class="${imgClass}" style="${imageStyle}" ${sizingAttrs} ${controlAttrs} loading="lazy" decoding="async">`;
            }).join('');

            const btnHtml = showControls ? `
                <div class="mt-1 ${effectiveAlign === 'center' ? 'text-center' : (effectiveAlign === 'bottom_left' ? 'text-left' : 'text-right')}">
                    <button onclick="event.stopPropagation(); window.showFigureAlignPopover(event, ${qidAttr})" class="inline-flex items-center text-[10px] font-sans text-brand-700 bg-brand-50 hover:bg-brand-100 border border-brand-200/80 rounded-md px-1.5 py-0.5 transition-colors shadow-sm">
                        <i class="fa-solid ${iconClass} text-[9px] mr-1 text-brand-500"></i> ${currentLabel} · ${currentSizeLabel}${countTag} <i class="fa-solid fa-chevron-down text-[8px] ml-1 opacity-70"></i>
                    </button>
                </div>
            ` : '';

            const imgControlHtml = `
                <div class="inline-block max-w-full relative group/fig">
                    <div class="flex flex-wrap items-center ${effectiveAlign === 'center' ? 'justify-center' : (effectiveAlign === 'bottom_left' ? 'justify-start' : 'justify-end')} gap-2">
                        ${imgsHtml}
                    </div>
                    ${btnHtml}
                </div>
            `;

            if (embedInSolSpace && ['bottom_left', 'center', 'bottom_right'].includes(effectiveAlign)) {
                return {
                    stemHtml: `<div>${stemText}</div>`,
                    imgHtml: imgControlHtml,
                    figAlign: effectiveAlign
                };
            }

            if (effectiveAlign === 'bottom_left') {
                return `<div>${stemText}</div><div class="my-2 text-left">${imgControlHtml}</div>`;
            } else if (effectiveAlign === 'center') {
                return `<div>${stemText}</div><div class="my-2 text-center">${imgControlHtml}</div>`;
            } else if (effectiveAlign === 'bottom_right') {
                return `<div>${stemText}</div><div class="my-2 text-right">${imgControlHtml}</div>`;
            } else { // default 'right': Give text 70%+ dominant width, constrain figure container to 160px
                const rightImgsHtml = imgSrcList.map((src, idx) => {
                    const controlAttrs = showControls
                        ? `data-figure-align-qid="${qidAttr}" title="点击或右击可切换插图排版位置 (图${idx + 1} 当前: ${currentLabel})"`
                        : '';
                    const rightDimensions = getFigureDimensions(figSize, 'right', imgSrcList.length);
                    const rightImgClass = showControls
                        ? 'paper-figure-image max-w-full object-contain rounded-lg border border-slate-200 shadow-sm cursor-pointer hover:ring-2 hover:ring-brand-500 hover:scale-[1.02] transition-all inline-block'
                        : 'paper-figure-image max-w-full object-contain rounded-lg border border-slate-200 shadow-sm inline-block';
                    return `<img src="${window.MathBankSafe.escapeAttribute(src)}" alt="题目配图 ${idx + 1}" class="${rightImgClass}" style="${figureImageStyle(rightDimensions)}" data-figure-size="${figSize}" data-figure-align="right" data-figure-image-count="${imgSrcList.length}" ${controlAttrs} loading="lazy" decoding="async">`;
                }).join('');

                const rightImgControlHtml = `
                    <div class="inline-block max-w-full relative group/fig">
                        <div class="flex flex-wrap items-center justify-end gap-1.5">
                            ${rightImgsHtml}
                        </div>
                        ${btnHtml}
                    </div>
                `;

                return `
                    <div class="flex items-start justify-between gap-3 my-1">
                        <div class="flex-1 min-w-0 pr-1" style="max-width: calc(100% - 170px);">${stemText}</div>
                        <div class="shrink-0 text-right" style="width: 160px; max-width: 160px;">${rightImgControlHtml}</div>
                    </div>
                `;
            }
        }
        
        if (embedInSolSpace) {
            return { stemHtml: stemText, imgHtml: null, figAlign: figAlign };
        }

        return stemText;
    }

    function buildQuestionCardContent(question) {
        let content = String(question && question.content || '');
        const hasQuestionImagePaths = Array.isArray(question && question.question_image_paths);
        const answerContent = String(question && question.answer_markdown || '').replace(/\\/g, '/');
        const answerAssetPaths = new Set();
        (Array.isArray(question && question.answer_tikz_assets) ? question.answer_tikz_assets : []).forEach((asset) => {
            if (!asset || typeof asset !== 'object') return;
            [asset.image_path, asset.reference_image_path].forEach((path) => {
                const safeUrl = window.MathBankSafe.safeImageUrl(path);
                if (safeUrl) answerAssetPaths.add(safeUrl);
            });
        });
        const imagePaths = hasQuestionImagePaths
            ? question.question_image_paths
            : (Array.isArray(question && question.image_paths) ? question.image_paths.filter((path) => {
                const safeUrl = window.MathBankSafe.safeImageUrl(path);
                if (!safeUrl || answerAssetPaths.has(safeUrl)) return false;
                const normalizedPath = String(path || '').replace(/\\/g, '/');
                const pathWithoutLeadingSlash = safeUrl.replace(/^\/+/, '');
                return !answerContent.includes(normalizedPath)
                    && !answerContent.includes(safeUrl)
                    && !answerContent.includes(pathWithoutLeadingSlash);
            }) : []);
        const registeredImageUrls = imagePaths
            .map(path => window.MathBankSafe.safeImageUrl(path))
            .filter(Boolean);
        content = content.replace(/\\includegraphics(?:\[[^\]]*\])?\{([^{}]+)\}/g, (match, source) => {
            const rawSource = String(source || '').trim();
            let safeUrl = window.MathBankSafe.safeImageUrl(rawSource);
            if (!safeUrl) {
                const filename = rawSource.replace(/\\/g, '/').split('/').pop();
                safeUrl = registeredImageUrls.find(url => url.split('/').pop() === filename) || '';
            }
            return safeUrl ? `![](${safeUrl})` : match;
        });
        const contentImageUrls = new Set();
        for (const match of content.matchAll(/!\[.*?\]\(([^)]+)\)/g)) {
            const safeUrl = window.MathBankSafe.safeImageUrl(match[1]);
            if (safeUrl) contentImageUrls.add(safeUrl);
        }
        const normalizedContent = content.replace(/\\/g, '/');
        const supplementalImageUrls = [];
        imagePaths.forEach((path) => {
            const safeUrl = window.MathBankSafe.safeImageUrl(path);
            const pathWithoutLeadingSlash = safeUrl.replace(/^\/+/, '');
            const isReferencedInContent = contentImageUrls.has(safeUrl)
                || normalizedContent.includes(safeUrl)
                || normalizedContent.includes(pathWithoutLeadingSlash);
            if (safeUrl && !isReferencedInContent && !supplementalImageUrls.includes(safeUrl)) {
                supplementalImageUrls.push(safeUrl);
            }
        });
        if (supplementalImageUrls.length === 0) return content;

        const supplementalMarkdown = supplementalImageUrls.map(url => `![](${url})`).join('\n');
        return content.trim()
            ? `${content}\n\n${supplementalMarkdown}`
            : supplementalMarkdown;
    }

        const choicesGridResizeObservers = new WeakMap();

        function getPreferredChoicesColumns(grid) {
            const stored = parseInt(grid.dataset.preferredColumns || '', 10);
            if ([1, 2, 4].includes(stored)) return stored;
            if (grid.classList.contains('grid-cols-1')) return 1;
            if (grid.classList.contains('grid-cols-2')) return 2;
            return 4;
        }

        function choicesGridOverflows(grid) {
            return Array.from(grid.children).some(item => {
                const content = item.querySelector('.choices-content') || item;
                return content.scrollWidth > content.clientWidth + 1;
            });
        }

        function adaptSingleChoicesGrid(grid) {
            if (!grid || !grid.isConnected || grid.clientWidth <= 0) return;
            const preferred = getPreferredChoicesColumns(grid);
            const candidates = [4, 2, 1].filter(cols => cols <= preferred);
            let selected = 1;

            for (const columns of candidates) {
                grid.style.setProperty('--choices-columns', String(columns));
                // Force the browser to resolve the candidate track widths before
                // comparing each rendered KaTeX option's real scroll width.
                void grid.offsetWidth;
                if (!choicesGridOverflows(grid)) {
                    selected = columns;
                    break;
                }
            }

            grid.style.setProperty('--choices-columns', String(selected));
            grid.dataset.choiceColumns = String(selected);
        }

        function adaptChoicesGridLayout(root) {
            if (!root) return;
            const grids = [];
            if (root.matches && root.matches('.choices-grid')) grids.push(root);
            if (root.querySelectorAll) grids.push(...root.querySelectorAll('.choices-grid'));

            grids.forEach(grid => {
                adaptSingleChoicesGrid(grid);
                if (typeof ResizeObserver !== 'undefined' && !choicesGridResizeObservers.has(grid)) {
                    const observer = new ResizeObserver(() => {
                        window.requestAnimationFrame(() => adaptSingleChoicesGrid(grid));
                    });
                    observer.observe(grid);
                    choicesGridResizeObservers.set(grid, observer);
                }
            });
        }
        window.adaptChoicesGridLayout = adaptChoicesGridLayout;

  // 讲义页面统一入口：把题库题（content + image_paths / question_image_paths）按模块二
  // 题卡排版写进 host。compact 只用于窄面板（题库选题、指定题目列表），配图略小。
  function renderInto(host, question, options) {
    if (!host || !question) return;
    var opts = options && typeof options === 'object' ? options : {};
    var content = buildQuestionCardContent(question);
    host.innerHTML = formatQuestionContentHtml(
      content,
      question.id,
      opts.figureAlign || question.figure_align || 'right',
      false,
      false,
      opts.figureSize || question.figure_size || 'auto'
    );
    if (opts.compact) host.classList.add('hq-compact');
    enhanceMath(host);
  }

  // 和模块二题库卡片一样：插入 HTML 后再跑一遍 KaTeX，并按容器宽度收窄选项列数
  function enhanceMath(scope) {
    if (!scope) return;
    if (typeof window.renderWorkbenchMath === 'function') {
      try {
        window.renderWorkbenchMath(scope, {
          delimiters: [
            { left: '$$', right: '$$', display: true },
            { left: '$', right: '$', display: false },
            { left: '\\(', right: '\\)', display: false },
            { left: '\\[', right: '\\]', display: true }
          ],
          throwOnError: false
        });
      } catch (error) { /* 公式坏了也不能挡住题干 */ }
    }
    try {
      adaptChoicesGridLayout(scope);
      initializeAutoFigureSizing(scope);
    } catch (error) { /* 布局自适应失败时保留默认列数 */ }
  }

  // 供 api.js / editor.js / paper.js 直接引用，避免各自再定义一份
  window.QuestionRender = {
    MathBankSafe: MathBankSafe,
    parseMarkdownWithMath: parseMarkdownWithMath,
    preprocessFormulaForKaTeX: preprocessFormulaForKaTeX,
    cleanChoiceStemParentheses: cleanChoiceStemParentheses,
    shouldPreserveInlinePaperImages: shouldPreserveInlinePaperImages,
    FIGURE_SIZE_VALUES: FIGURE_SIZE_VALUES,
    FIGURE_SIZE_LABELS: FIGURE_SIZE_LABELS,
    normalizeFigureSize: normalizeFigureSize,
    getQuestionFigSize: getQuestionFigSize,
    getFigureDimensions: getFigureDimensions,
    getDetachedFigureMetrics: getDetachedFigureMetrics,
    figureImageStyle: figureImageStyle,
    applyAutoFigureImageSize: applyAutoFigureImageSize,
    initializeAutoFigureSizing: initializeAutoFigureSizing,
    formatQuestionContentHtml: formatQuestionContentHtml,
    buildQuestionCardContent: buildQuestionCardContent,
    renderInto: renderInto,
    adaptChoicesGridLayout: adaptChoicesGridLayout
  };
})();
