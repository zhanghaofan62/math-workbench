        function setupUploadHandlers() {
            // Setup Illustration drag and drop
            const illDropZone = document.getElementById('illustrationDropZone');
            const illFileInput = document.getElementById('illustrationFileInput');
            
            illDropZone.onclick = () => illFileInput.click();
            
            illFileInput.onchange = () => {
                if (illFileInput.files.length > 0) {
                    uploadIllustration(illFileInput.files[0]);
                    illFileInput.value = ''; // Reset so same file can be uploaded again
                }
            };
            
            setupDragDropListeners(illDropZone, (file) => uploadIllustration(file));
            setupPasteListener(illDropZone, (file) => uploadIllustration(file));
            setupPasteListener(document.getElementById('editContent'), (file) => uploadIllustration(file));

            // Setup OCR drag and drop
            const ocrDropZone = document.getElementById('ocrDropZone');
            const ocrFileInput = document.getElementById('ocrFileInput');
            
            ocrDropZone.onclick = () => ocrFileInput.click();
            
            ocrFileInput.onchange = () => {
                if (ocrFileInput.files.length > 0) {
                    runOcr(ocrFileInput.files[0]);
                    ocrFileInput.value = ''; // Reset so same file can be uploaded again
                }
            };
            
            setupDragDropListeners(ocrDropZone, (file) => runOcr(file));
            setupPasteListener(document.getElementById('ocrDropZone'), (file) => runOcr(file));

            // Setup Question Content OCR file input and Drop Zone
            const contentOcrDropZone = document.getElementById('contentOcrDropZone');
            const contentOcrFileInput = document.getElementById('contentOcrFileInput');
            
            contentOcrDropZone.onclick = () => contentOcrFileInput.click();
            
            contentOcrFileInput.onchange = () => {
                if (contentOcrFileInput.files.length > 0) {
                    runContentOcr(contentOcrFileInput.files[0]);
                    contentOcrFileInput.value = ''; // Reset so same file can be uploaded again
                }
            };
            
            setupDragDropListeners(contentOcrDropZone, (file) => runContentOcr(file));
            setupPasteListener(contentOcrDropZone, (file) => runContentOcr(file));

            // Setup Image Answer Drag and Drop
            const imageAnswerDropZone = document.getElementById('imageAnswerDropZone');
            const imageAnswerFileInput = document.getElementById('imageAnswerFileInput');
            
            if (imageAnswerDropZone) {
                imageAnswerDropZone.onclick = () => imageAnswerFileInput.click();
                
                imageAnswerFileInput.onchange = () => {
                    if (imageAnswerFileInput.files.length > 0) {
                        for (let i = 0; i < imageAnswerFileInput.files.length; i++) {
                            uploadAnswerImage(imageAnswerFileInput.files[i]);
                        }
                        imageAnswerFileInput.value = ''; // Reset so same file can be uploaded again
                    }
                };
                
                setupDragDropListeners(imageAnswerDropZone, (file) => uploadAnswerImage(file));
                setupPasteListener(imageAnswerDropZone, (file) => uploadAnswerImage(file));
            }

            // Keyboard accessibility for drag & drop zones (allowing Enter or Space key to trigger file selection)
            [illDropZone, ocrDropZone, contentOcrDropZone, imageAnswerDropZone].forEach(zone => {
                if (zone) {
                    zone.addEventListener('keydown', (e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                            e.preventDefault();
                            zone.click();
                        }
                    });
                }
            });

            // Initialize and persist state of skipTikz checkboxes in localStorage
            const contentSkipBox = document.getElementById('contentOcrSkipTikz');
            const answerSkipBox = document.getElementById('answerOcrSkipTikz');

            if (contentSkipBox) {
                const savedContentState = localStorage.getItem('contentOcrSkipTikz');
                if (savedContentState !== null) {
                    contentSkipBox.checked = (savedContentState === 'true');
                }
                contentSkipBox.addEventListener('change', () => {
                    localStorage.setItem('contentOcrSkipTikz', contentSkipBox.checked);
                });
            }

            if (answerSkipBox) {
                const savedAnswerState = localStorage.getItem('answerOcrSkipTikz');
                if (savedAnswerState !== null) {
                    answerSkipBox.checked = (savedAnswerState === 'true');
                }
                answerSkipBox.addEventListener('change', () => {
                    localStorage.setItem('answerOcrSkipTikz', answerSkipBox.checked);
                });
            }

            // Global smart clipboard paste routing for images/screenshots (Euclidean distance matching to closest visible DropZone)
            window.addEventListener('paste', (e) => {
                const items = (e.clipboardData || e.originalEvent.clipboardData).items;
                let hasImage = false;
                let imageFile = null;
                
                for (let index in items) {
                    const item = items[index];
                    if (item.kind === 'file' && item.type.startsWith('image/')) {
                        hasImage = true;
                        imageFile = item.getAsFile();
                        break;
                    }
                }
                
                if (hasImage && imageFile) {
                    // Define all potential target zones with their corresponding elements and handlers
                    const targets = [
                        {
                            element: document.getElementById('illustrationDropZone'),
                            handler: (file) => uploadIllustration(file)
                        },
                        {
                            element: document.getElementById('contentOcrDropZone'),
                            handler: (file) => runContentOcr(file)
                        },
                        {
                            element: document.getElementById('ocrDropZone'),
                            handler: (file) => runOcr(file)
                        },
                        {
                            element: document.getElementById('imageAnswerDropZone'),
                            handler: (file) => uploadAnswerImage(file)
                        }
                    ];
                    
                    // Filter to only get elements that are actually visible on screen
                    const visibleTargets = targets.filter(t => {
                        return t.element && t.element.offsetParent !== null;
                    });
                    
                    if (visibleTargets.length > 0) {
                        // Calculate coordinates of the center of the viewport
                        const viewCenterX = window.innerWidth / 2;
                        const viewCenterY = window.innerHeight / 2;
                        
                        let bestTarget = null;
                        let minDistance = Infinity;
                        
                        visibleTargets.forEach(t => {
                            const rect = t.element.getBoundingClientRect();
                            const centerX = rect.left + rect.width / 2;
                            const centerY = rect.top + rect.height / 2;
                            
                            // Euclidean distance to viewport center
                            const dx = centerX - viewCenterX;
                            const dy = centerY - viewCenterY;
                            const dist = Math.sqrt(dx * dx + dy * dy);
                            
                            if (dist < minDistance) {
                                minDistance = dist;
                                bestTarget = t;
                            }
                        });
                        
                        if (bestTarget) {
                            bestTarget.handler(imageFile);
                            e.preventDefault();
                            return;
                        }
                    }
                    
                    // Fallback to upload as illustration if no targets are visible
                    uploadIllustration(imageFile);
                    e.preventDefault();
                }
            });
        }
        function setupDragDropListeners(zone, onFileReceived) {
            ['dragenter', 'dragover'].forEach(eventName => {
                zone.addEventListener(eventName, (e) => {
                    e.preventDefault();
                    zone.classList.add('border-brand-500', 'bg-brand-50/20');
                }, false);
            });
            
            ['dragleave', 'drop'].forEach(eventName => {
                zone.addEventListener(eventName, (e) => {
                    e.preventDefault();
                    zone.classList.remove('border-brand-500', 'bg-brand-50/20');
                }, false);
            });
            
            zone.addEventListener('drop', (e) => {
                const dt = e.dataTransfer;
                const files = dt.files;
                if (files.length > 0) {
                    for (let i = 0; i < files.length; i++) {
                        onFileReceived(files[i]);
                    }
                }
            }, false);
        }

        // Paste clipboard screen captures handler
        function setupPasteListener(element, onFileReceived) {
            element.addEventListener('paste', (e) => {
                const items = (e.clipboardData || e.originalEvent.clipboardData).items;
                for (let index in items) {
                    const item = items[index];
                    if (item.kind === 'file') {
                        const blob = item.getAsFile();
                        onFileReceived(blob);
                        e.preventDefault();
                        e.stopPropagation();
                    }
                }
            });
        }

        // Clean and strip leading question numbers and exclamation noise from OCR LaTeX results
        function cleanMathOcrText(text) {
            if (!text) return '';
            
            // 1. Strip LaTeX thin space \!, \, and literal ! / ！
            let cleaned = text.replace(/\\!/g, '');
            cleaned = cleaned.replace(/\\,/g, ''); // Remove all \, thin spaces
             // Protect markdown image starting indicator ![, replace other exclamation marks, and restore
             cleaned = cleaned.replace(/!\[/g, '___MARKDOWN_IMG_START___');
             cleaned = cleaned.replace(/[!！]/g, '');
             cleaned = cleaned.replace(/___MARKDOWN_IMG_START___/g, '![');
            
            // 2. Strip leading question numbers recursively (e.g., "一、 1. " -> "1. " -> "")
            let prev = '';
            while (cleaned !== prev) {
                prev = cleaned;
                cleaned = cleaned.trim();
                
                // Pattern 1: "第 1 题", "第1题", "第1题、" etc.
                cleaned = cleaned.replace(/^第\s*\d+\s*题[\s\.\,，、．\:\：\-\—\~]*/i, '');
                
                // Pattern 2: Chinese numbers "一、", "十一．", etc.
                cleaned = cleaned.replace(/^[一二三四五六七八九十百]+[\s、．\.\,，\:\：\-\—\~]+/i, '');
                
                // Pattern 3: parenthesized or bracketed numbers: (1), （2）, [3], 【4】
                cleaned = cleaned.replace(/^[\(（\[【]\s*\d+\s*[\)）\]】][\s\.\,，、．\:\：\-\—\~]*/i, '');
                
                // Pattern 4: normal digits followed by punctuation: 1., 12、, 3, 4．, etc.
                cleaned = cleaned.replace(/^\d+[\s\.\,，、．\:\：\-\—\~]+/, '');
                
                // Pattern 5: "例 1:", "例题 1:", "例1", "例题1：", etc.
                cleaned = cleaned.replace(/^例(?:题)?\s*\d+[\s\.\,，、．\:\：\-\—\~]*/i, '');
            }
            
            return cleaned.trim();
        }

        let aiSolveRequestSequence = 0;
        let aiSolveCompletionTimer = null;

        function isAiSolveRequestCurrent(sequence, controller, editorSnapshot) {
            return sequence === aiSolveRequestSequence &&
                controller === aiSolveAbortController &&
                !controller.signal.aborted &&
                EditorState.isCurrent(editorSnapshot);
        }

        function resetAiSolveUi(resetProgress = false) {
            const btn = document.getElementById('aiSolveBtn');
            const loader = document.getElementById('aiLoadingIndicator');
            const progressBar = document.getElementById('aiSolveProgressBar');
            if (btn) {
                btn.disabled = false;
                btn.classList.remove('opacity-50', 'pointer-events-none');
            }
            if (loader) loader.classList.add('hidden');
            if (resetProgress && progressBar) progressBar.style.width = '0%';
        }

        function abortActiveAiSolve() {
            const controller = aiSolveAbortController;
            const hadActiveRequest = Boolean(controller || aiSolveCompletionTimer);
            aiSolveRequestSequence += 1;
            aiSolveAbortController = null;
            if (aiSolveCompletionTimer) {
                clearTimeout(aiSolveCompletionTimer);
                aiSolveCompletionTimer = null;
            }
            if (controller) controller.abort();
            if (hadActiveRequest) resetAiSolveUi(true);
            return hadActiveRequest;
        }

        // EditorState calls this one boundary whenever a question, draft or new
        // editor session takes ownership of the form.
        window.invalidateEditorSessionAsyncWork = () => cancelAllOcr(false);

        // Cancel and abort all active OCR processes (both content and answer OCR)
        function cancelAllOcr(clearWhenIdle = true) {
            let aborted = false;
            
            // Handle content OCR abort
            if (contentOcrAbortController) {
                contentOcrAbortController.abort();
                contentOcrAbortController = null;
                aborted = true;
                
                // Hide loading text and update status badge for content OCR preview
                const contentOcrLoadingText = document.getElementById('contentOcrStatusLoadingText');
                const contentOcrStatusBadge = document.getElementById('contentOcrStatusBadge');
                if (contentOcrLoadingText) contentOcrLoadingText.classList.add('hidden');
                if (contentOcrStatusBadge) {
                    contentOcrStatusBadge.classList.remove('hidden');
                    contentOcrStatusBadge.textContent = '已取消识别 (点击可更换图片)';
                }
            }
            
            // Handle answer OCR abort
            if (answerOcrAbortController) {
                answerOcrAbortController.abort();
                answerOcrAbortController = null;
                aborted = true;
                
                // Hide loading text and update status badge for answer OCR preview
                const ocrStatusLoadingText = document.getElementById('ocrStatusLoadingText');
                const ocrStatusBadge = document.getElementById('ocrStatusBadge');
                if (ocrStatusLoadingText) ocrStatusLoadingText.classList.add('hidden');
                if (ocrStatusBadge) {
                    ocrStatusBadge.classList.remove('hidden');
                    ocrStatusBadge.textContent = '已取消识别 (点击可更换图片)';
                }
            }

            // Handle AI solve abort
            if (abortActiveAiSolve()) {
                aborted = true;
            }
            
            if (aborted) {
                // Restore loading indicator and dropzone UI states (but keep image preview)
                const contentOcrDropZone = document.getElementById('contentOcrDropZone');
                const contentOcrLoading = document.getElementById('contentOcrLoadingIndicator');
                if (contentOcrDropZone && contentOcrLoading) {
                    contentOcrLoading.classList.add('hidden');
                    contentOcrDropZone.classList.remove('hidden');
                }
                
                const ocrDropZone = document.getElementById('ocrDropZone');
                const ocrLoading = document.getElementById('ocrLoadingIndicator');
                if (ocrDropZone && ocrLoading) {
                    ocrLoading.classList.add('hidden');
                    ocrDropZone.classList.remove('hidden');
                }
                
                showToast('OCR 识别已取消，按 ESC 可清除图片', 'info');
            } else if (clearWhenIdle) {
                // If no active OCR process is running, clear all image previews and results completely
                clearContentOcrPreview();
                clearOcrPreview();
                showToast('已清除当前识图状态与图片', 'info');
            }
        }

        // Global Esc key listener for canceling OCR & closing lightbox
        window.addEventListener('keydown', (e) => {
            if (e.key === 'Escape' || e.key === 'Esc') {
                const figureLayoutPopover = document.getElementById('editorFigureLayoutPopover');
                if (figureLayoutPopover) {
                    e.preventDefault();
                    const returnFocus = figureLayoutPopover._returnFocus;
                    figureLayoutPopover.remove();
                    if (returnFocus && typeof returnFocus.focus === 'function') {
                        returnFocus.focus({ preventScroll: true });
                    }
                    return;
                }
                const lightbox = document.getElementById('imageLightbox');
                if (lightbox && !lightbox.classList.contains('hidden')) {
                    closeLightbox();
                } else {
                    cancelAllOcr();
                }
            }
        });

        // 1. Upload Illustration handler
        function uploadIllustration(file) {
            if (!file.type.startsWith('image/')) {
                showToast('请上传有效的图片格式！', 'error');
                return;
            }
            
            const formData = new FormData();
            formData.append('file', file);
            const editorSession = EditorState.snapshot();
            
            showToast('正在上传插图...', 'info');
            
            fetch('/api/upload', {
                method: 'POST',
                body: formData
            })
            .then(r => r.json())
            .then(data => {
                if (!EditorState.isCurrent(editorSession)) return;
                if (data.status === 'success') {
                    showToast('图片上传成功！');
                    uploadedImages.push(data.file_path);
                    renderIllustrationBadges();
                    
                    // Insert image markdown tag into textarea where cursor is
                    insertImageTag(data.file_path);
                } else {
                    showToast(data.message, 'error');
                }
            })
            .catch(err => {
                if (!EditorState.isCurrent(editorSession)) return;
                showToast('上传图片出错: ' + err, 'error');
            });
        }

        function insertImageTag(filePath) {
            const textarea = document.getElementById('editContent');
            const markdownTag = `\n\n![插图](${filePath})\n\n`;
            
            const startPos = textarea.selectionStart;
            const endPos = textarea.selectionEnd;
            const originalVal = textarea.value;
            
            textarea.value = originalVal.substring(0, startPos) + markdownTag + originalVal.substring(endPos);
            
            // Dispatch input event to refresh preview
            textarea.dispatchEvent(new Event('input'));
            textarea.focus();
            
            // Put cursor right after inserted image
            const newCursorPos = startPos + markdownTag.length;
            textarea.setSelectionRange(newCursorPos, newCursorPos);
        }

        function insertRegisteredIllustrationAtCursor(index) {
            const path = Array.isArray(uploadedImages) ? uploadedImages[index] : '';
            const safePath = window.MathBankSafe.safeImageUrl(path || '');
            if (!safePath) return;
            insertImageTag(safePath);
            showToast('图片标签已插入题干光标位置');
        }
        window.insertRegisteredIllustrationAtCursor = insertRegisteredIllustrationAtCursor;

        function choiceOptionInsertionPoints(source) {
            const text = String(source || '');
            const points = [];
            const choicesBlock = /\\begin\{choices\}([\s\S]*?)\\end\{choices\}/i.exec(text);
            if (choicesBlock) {
                const blockStart = choicesBlock.index + choicesBlock[0].indexOf(choicesBlock[1]);
                const itemPattern = /\\item\b/g;
                const items = [];
                let match;
                while ((match = itemPattern.exec(choicesBlock[1])) !== null) {
                    items.push({
                        bodyStart: blockStart + match.index + match[0].length,
                        bodyEnd: blockStart + match.index,
                        label: String.fromCharCode(65 + items.length)
                    });
                }
                items.forEach((item, index) => {
                    const end = index + 1 < items.length
                        ? items[index + 1].bodyEnd
                        : choicesBlock.index + choicesBlock[0].lastIndexOf('\\end{choices}');
                    const rawContent = text.slice(item.bodyStart, end);
                    const trailingWhitespace = rawContent.match(/\s*$/)[0].length;
                    const insertAt = end - trailingWhitespace;
                    points.push({
                        label: item.label,
                        insertAt,
                        content: text.slice(item.bodyStart, insertAt),
                        lineOption: false
                    });
                });
                return points;
            }

            const linePattern = /(^|\r?\n)([ \t]*)([A-H])(?:[\.．、)）:：])([ \t]*)/g;
            const matches = [];
            let match;
            while ((match = linePattern.exec(text)) !== null) {
                matches.push({
                    label: match[3].toUpperCase(),
                    markerStart: match.index + match[1].length,
                    bodyStart: match.index + match[0].length
                });
            }
            matches.forEach((item, index) => {
                const end = index + 1 < matches.length ? matches[index + 1].markerStart : text.length;
                const rawContent = text.slice(item.bodyStart, end);
                const trailingWhitespace = rawContent.match(/\s*$/)[0].length;
                const insertAt = end - trailingWhitespace;
                points.push({
                    label: item.label,
                    markerStart: item.markerStart,
                    insertAt,
                    content: text.slice(item.bodyStart, insertAt),
                    lineOption: true
                });
            });
            return points;
        }

        function canAssignRegisteredIllustrationsToChoices() {
            const type = document.getElementById('editQType')?.value || '';
            if (!['single_choice', 'multi_choice', 'choice'].includes(type)) return false;
            const textarea = document.getElementById('editContent');
            if (!textarea || !Array.isArray(uploadedImages) || !uploadedImages.length) return false;
            const points = choiceOptionInsertionPoints(textarea.value);
            if (!points.length) return false;
            const anchored = new Set();
            for (const match of String(textarea.value || '').matchAll(/!\[[^\]]*\]\(([^)]+)\)/g)) {
                const safePath = window.MathBankSafe.safeImageUrl(match[1]);
                if (safePath) anchored.add(safePath);
            }
            const available = uploadedImages.map(path => window.MathBankSafe.safeImageUrl(path)).filter(path => path && !anchored.has(path));
            return points.some(point => !/!\[[^\]]*\]\([^)]+\)/.test(point.content)) && available.length > 0;
        }

        function updateIllustrationActions() {
            const actions = document.getElementById('illustrationActions');
            const button = document.getElementById('assignChoiceImagesBtn');
            const visible = canAssignRegisteredIllustrationsToChoices();
            if (actions) actions.classList.toggle('hidden', !visible);
            if (button) button.disabled = !visible;
        }
        window.updateIllustrationActions = updateIllustrationActions;

        function assignRegisteredIllustrationsToChoices() {
            const textarea = document.getElementById('editContent');
            if (!textarea) return;
            let source = textarea.value;
            let points = choiceOptionInsertionPoints(source);
            const plainFourChoiceLines = points.length === 4
                && points.every(point => point.lineOption)
                && points.map(point => point.label).join('') === 'ABCD';
            if (plainFourChoiceLines) {
                const stem = source.slice(0, points[0].markerStart).trimEnd();
                const options = points.map(point => `\\item ${point.content.trim()}`).join('\n');
                source = `${stem ? `${stem}\n\n` : ''}\\begin{choices}\n${options}\n\\end{choices}`;
                points = choiceOptionInsertionPoints(source);
            }
            const anchored = new Set();
            for (const match of String(source || '').matchAll(/!\[[^\]]*\]\(([^)]+)\)/g)) {
                const safePath = window.MathBankSafe.safeImageUrl(match[1]);
                if (safePath) anchored.add(safePath);
            }
            const available = (Array.isArray(uploadedImages) ? uploadedImages : [])
                .map(path => window.MathBankSafe.safeImageUrl(path))
                .filter(path => path && !anchored.has(path));
            const targets = points.filter(point => !/!\[[^\]]*\]\([^)]+\)/.test(point.content));
            const count = Math.min(targets.length, available.length);
            if (!count) {
                showToast('没有可分配到选项的未锚定图片', 'info');
                return;
            }
            const inserts = targets.slice(0, count).map((point, index) => ({
                at: point.insertAt,
                value: point.content.trim()
                    ? `\n![选项${point.label}](${available[index]})`
                    : ` ![选项${point.label}](${available[index]}) `
            })).sort((left, right) => right.at - left.at);
            let next = source;
            inserts.forEach(item => {
                next = next.slice(0, item.at) + item.value + next.slice(item.at);
            });
            textarea.value = next;
            textarea.dispatchEvent(new Event('input', { bubbles: true }));
            renderIllustrationBadges();
            showToast(`已按顺序插入 ${count} 张图片${plainFourChoiceLines ? '，并整理为标准选择题格式' : ''}`, 'success');
        }
        window.assignRegisteredIllustrationsToChoices = assignRegisteredIllustrationsToChoices;

        const EDITOR_FIGURE_SIZE_LABELS = {
            auto: '自动',
            small: '小',
            medium: '中',
            large: '大'
        };
        const EDITOR_FIGURE_ALIGN_LABELS = {
            right: '题干右侧',
            bottom_left: '下方居左',
            center: '下方居中',
            bottom_right: '下方居右'
        };

        function currentEditorFigureLayout() {
            const snapshot = window.FigureLayoutState && typeof window.FigureLayoutState.snapshot === 'function'
                ? window.FigureLayoutState.snapshot()
                : {};
            const align = ['right', 'bottom_left', 'center', 'bottom_right'].includes(snapshot.figure_align)
                ? snapshot.figure_align
                : 'right';
            const size = ['auto', 'small', 'medium', 'large'].includes(snapshot.figure_size)
                ? snapshot.figure_size
                : 'auto';
            return { align, size };
        }

        function editorFigureDimensions(size, align, count) {
            if (align === 'right') {
                return count > 1
                    ? { maxWidth: 125, maxHeight: 115 }
                    : { maxWidth: 155, maxHeight: 135 };
            }
            if (size === 'medium') return { maxWidth: 320, maxHeight: 240 };
            if (size === 'large') return { maxWidth: 420, maxHeight: 300 };
            if (size === 'auto' && count > 1) return { maxWidth: 150, maxHeight: 140 };
            return { maxWidth: 200, maxHeight: 170 };
        }

        function hasDetachedEditorFigureGroup(sourceText) {
            const source = String(sourceText || '');
            const imagePattern = /!\[.*?\]\(([^)]+)\)/g;
            const matches = [...source.matchAll(imagePattern)];
            if (matches.length === 0) return false;
            const firstImageIndex = matches[0].index || 0;
            return source.slice(firstImageIndex).replace(imagePattern, '').trim().length === 0;
        }

        function applyEditorFigureLayoutPreview(targetContainer = null, sourceText = null) {
            const textarea = document.getElementById('editContent');
            if (!textarea && sourceText === null) return;
            const source = String(sourceText === null ? (textarea && textarea.value || '') : sourceText);
            const imagePattern = /!\[.*?\]\(([^)]+)\)/g;
            const matches = [...source.matchAll(imagePattern)];
            if (!hasDetachedEditorFigureGroup(source)) return;

            // Keep table/interleaved images at their authored anchors, matching
            // the paper preview's existing semantic-position safeguard.
            const layout = currentEditorFigureLayout();
            const targetUrls = new Set(matches
                .map(match => window.MathBankSafe.safeImageUrl(match[1]))
                .filter(Boolean)
                .map(path => new URL(path, document.baseURI).href));
            const count = targetUrls.size;
            const effectiveAlign = count > 1 && layout.align === 'right' ? 'center' : layout.align;
            const baseDimensions = editorFigureDimensions(layout.size, effectiveAlign, count);

            const containers = targetContainer
                ? [targetContainer]
                : ['contentPreview', 'paperContent'].map(containerId => document.getElementById(containerId));
            containers.forEach(container => {
                if (!container) return;
                const images = Array.from(container.querySelectorAll('img')).filter(image => {
                    try {
                        return targetUrls.has(new URL(image.getAttribute('src') || '', document.baseURI).href);
                    } catch (_error) {
                        return false;
                    }
                });
                if (effectiveAlign === 'right' && images.length === 1) {
                    const rightWrapper = images[0].parentElement;
                    if (rightWrapper) {
                        rightWrapper.style.float = 'right';
                        rightWrapper.style.margin = '0 0 0.5rem 0.75rem';
                        container.insertBefore(rightWrapper, container.firstChild);
                        container.style.display = 'flow-root';
                    }
                } else {
                    images.forEach(image => {
                        if (image.parentElement) container.appendChild(image.parentElement);
                    });
                    container.style.display = '';
                }
                images.forEach(image => {
                    image.dataset.editorFigureLayout = 'true';
                    image.setAttribute('role', 'button');
                    image.setAttribute('tabindex', '0');
                    image.setAttribute(
                        'aria-label',
                        `调整插图排版：${EDITOR_FIGURE_ALIGN_LABELS[layout.align]}，${EDITOR_FIGURE_SIZE_LABELS[layout.size]}`
                    );
                    image.setAttribute('title', '点击调整插图排版；按住 Cmd/Ctrl 点击查看原图');
                    image.classList.remove('cursor-zoom-in');
                    image.classList.add('cursor-pointer');
                    const wrapper = image.parentElement;
                    if (wrapper) {
                        wrapper.style.textAlign = effectiveAlign === 'center'
                            ? 'center'
                            : (effectiveAlign === 'bottom_left' ? 'left' : 'right');
                        wrapper.style.maxWidth = '100%';
                        if (effectiveAlign !== 'right') {
                            wrapper.style.float = 'none';
                            wrapper.style.marginLeft = '0';
                        }
                    }
                    image.style.width = 'auto';
                    image.style.height = 'auto';
                    image.style.maxWidth = `min(100%, ${baseDimensions.maxWidth}px)`;
                    image.style.maxHeight = `${baseDimensions.maxHeight}px`;

                    if (layout.size !== 'auto' || effectiveAlign === 'right' || count !== 1) return;
                    const resolveAuto = () => {
                        if (!(image.naturalWidth > 0) || !(image.naturalHeight > 0)) return;
                        const wide = image.naturalWidth / image.naturalHeight >= 1.6;
                        image.style.maxWidth = `min(100%, ${wide ? 420 : 200}px)`;
                        image.style.maxHeight = `${wide ? 300 : 170}px`;
                    };
                    if (image.complete) resolveAuto();
                    else image.addEventListener('load', resolveAuto, { once: true });
                });
            });
        }
        window.applyEditorFigureLayoutPreview = applyEditorFigureLayoutPreview;

        window.setEditorFigureLayout = function(kind, value) {
            if (!window.FigureLayoutState) return;
            if (kind === 'align') {
                window.FigureLayoutState.setAlign(value);
                window.FigureLayoutState.setCustomAlign(true);
                if (value === 'right' && ['medium', 'large'].includes(window.FigureLayoutState.size)) {
                    window.FigureLayoutState.setSize('small');
                }
            }
            if (kind === 'size') {
                window.FigureLayoutState.setSize(value);
                if (['medium', 'large'].includes(value)
                        && window.FigureLayoutState.align === 'right') {
                    window.FigureLayoutState.setAlign('bottom_right');
                    window.FigureLayoutState.setCustomAlign(true);
                }
            }

            const popover = document.getElementById('editorFigureLayoutPopover');
            if (popover) popover.remove();
            if (typeof window.renderIllustrationBadges === 'function') {
                window.renderIllustrationBadges();
            }
            applyEditorFigureLayoutPreview();

            const textarea = document.getElementById('editContent');
            if (textarea) textarea.dispatchEvent(new Event('input'));
            setTimeout(applyEditorFigureLayoutPreview, 320);
        };

        window.showEditorFigureLayoutPopover = function(event) {
            event.preventDefault();
            event.stopPropagation();
            const existing = document.getElementById('editorFigureLayoutPopover');
            if (existing) existing.remove();

            const layout = currentEditorFigureLayout();
            const popover = document.createElement('div');
            popover.id = 'editorFigureLayoutPopover';
            popover.setAttribute('role', 'dialog');
            popover.setAttribute('aria-label', '调整插图排版');
            popover.className = 'fixed z-50 w-64 rounded-2xl border border-slate-200 bg-white/95 p-2 font-sans text-xs text-slate-700 shadow-xl backdrop-blur-md dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100';
            const anchor = event.target && event.target.closest
                ? event.target.closest('img[data-editor-figure-layout]')
                : null;
            const anchorRect = anchor ? anchor.getBoundingClientRect() : null;
            popover._returnFocus = anchor || document.activeElement;
            let left = event.clientX > 0
                ? event.clientX + 5
                : (anchorRect ? anchorRect.right + 5 : 8);
            let top = event.clientY > 0
                ? event.clientY + 5
                : (anchorRect ? anchorRect.top : 8);
            if (left + 256 > window.innerWidth) left = window.innerWidth - 266;
            if (top + 238 > window.innerHeight) top = window.innerHeight - 248;
            popover.style.left = `${Math.max(8, left)}px`;
            popover.style.top = `${Math.max(8, top)}px`;

            const alignButtons = ['right', 'bottom_left', 'center', 'bottom_right'].map(align => `
                <button type="button" onclick="window.setEditorFigureLayout('align', '${align}')"
                    aria-label="插图位置：${EDITOR_FIGURE_ALIGN_LABELS[align]}"
                    aria-pressed="${layout.align === align ? 'true' : 'false'}"
                    class="min-w-0 rounded-md border px-2 py-1.5 text-[10px] ${layout.align === align ? 'border-brand-200 bg-brand-50 font-bold text-brand-700' : 'border-slate-200 text-slate-500 hover:border-brand-200 hover:text-brand-600 dark:border-slate-600 dark:text-slate-300'}">${EDITOR_FIGURE_ALIGN_LABELS[align]}</button>
            `).join('');
            const sizeButtons = ['auto', 'small', 'medium', 'large'].map(size => `
                <button type="button" onclick="window.setEditorFigureLayout('size', '${size}')"
                    aria-pressed="${layout.size === size ? 'true' : 'false'}"
                    class="min-w-0 flex-1 rounded-md border px-1 py-1 text-[10px] ${layout.size === size ? 'border-brand-200 bg-brand-50 font-bold text-brand-700' : 'border-slate-200 text-slate-500 hover:border-brand-200 hover:text-brand-600 dark:border-slate-600 dark:text-slate-300'}">${EDITOR_FIGURE_SIZE_LABELS[size]}</button>
            `).join('');
            popover.innerHTML = `
                <div class="mb-2 flex items-center justify-between border-b border-slate-100 px-1 pb-1.5 font-bold dark:border-slate-700">
                    <span><i class="fa-solid fa-sliders mr-1 text-brand-500"></i>插图排版</span>
                    <button type="button" onclick="document.getElementById('editorFigureLayoutPopover').remove()" aria-label="关闭插图排版" class="text-slate-400 hover:text-slate-600"><i class="fa-solid fa-xmark"></i></button>
                </div>
                <div class="mb-2">
                    <div class="mb-1 text-[10px] text-slate-400">位置</div>
                    <div class="grid grid-cols-2 gap-1">${alignButtons}</div>
                </div>
                <div>
                    <div class="mb-1 flex justify-between text-[10px] text-slate-400"><span>尺寸</span><span>${layout.align === 'right' ? '中/大图自动改为下方居右' : '下方布局生效'}</span></div>
                    <div class="flex gap-1">${sizeButtons}</div>
                </div>
                <div class="mt-2 text-[9px] text-slate-400">随题目保存后写入题库</div>
            `;
            document.body.appendChild(popover);
            const activeChoice = popover.querySelector('[aria-pressed="true"]');
            if (activeChoice) activeChoice.focus({ preventScroll: true });

            const closeHandler = function(closeEvent) {
                if (!popover.contains(closeEvent.target)) {
                    popover.remove();
                    document.removeEventListener('click', closeHandler);
                }
            };
            setTimeout(() => document.addEventListener('click', closeHandler), 0);
        };

        function handleEditorFigureLayoutPreviewClick(event) {
            const image = event.target && event.target.closest
                ? event.target.closest('img[data-editor-figure-layout]')
                : null;
            if (!image || event.metaKey || event.ctrlKey) return;
            event.preventDefault();
            event.stopPropagation();
            window.showEditorFigureLayoutPopover(event);
        }

        function handleEditorFigureLayoutPreviewKeydown(event) {
            const image = event.target && event.target.closest
                ? event.target.closest('img[data-editor-figure-layout]')
                : null;
            if (!image || (event.key !== 'Enter' && event.key !== ' ')) return;
            event.preventDefault();
            event.stopPropagation();
            window.showEditorFigureLayoutPopover(event);
        }

        // Capture before api.js's generic image opener so a normal click edits
        // layout. Cmd/Ctrl-click intentionally falls through to view the source.
        document.addEventListener('click', handleEditorFigureLayoutPreviewClick, true);
        document.addEventListener('keydown', handleEditorFigureLayoutPreviewKeydown, true);

        function renderIllustrationBadges() {
            const listContainer = document.getElementById('illustrationsList');
            if (!listContainer) return;
            listContainer.innerHTML = '';

            const hiddenReferencePaths = new Set(TikzState.referencePaths());
            let layoutChipRendered = false;
            const textarea = document.getElementById('editContent');
            const allowLayoutControls = hasDetachedEditorFigureGroup(textarea ? textarea.value : '');

            uploadedImages.forEach((path, idx) => {
                if (hiddenReferencePaths.has(path)) return;
                const filename = path.split('/').pop();
                const safeFilename = window.MathBankSafe.escapeText(filename);
                const safeFilenameAttr = window.MathBankSafe.escapeAttribute(filename);
                const layout = currentEditorFigureLayout();
                const layoutLabel = `${EDITOR_FIGURE_ALIGN_LABELS[layout.align]} · ${EDITOR_FIGURE_SIZE_LABELS[layout.size]}`;
                const showLayoutChip = allowLayoutControls && !layoutChipRendered;
                if (showLayoutChip) layoutChipRendered = true;
                const fileDisplay = allowLayoutControls
                    ? `<button type="button" onclick="window.showEditorFigureLayoutPopover(event)" class="flex min-w-0 items-center gap-1.5 text-left hover:text-brand-600" title="点击调整${window.MathBankSafe.escapeAttribute(layoutLabel)}">
                            <i class="fa-solid fa-file-image shrink-0 text-brand-500"></i>
                            <span class="truncate max-w-[100px]" title="${safeFilenameAttr}">${safeFilename}</span>
                            ${showLayoutChip ? `<span class="shrink-0 rounded bg-brand-50 px-1 py-0.5 text-[9px] text-brand-600">${window.MathBankSafe.escapeText(EDITOR_FIGURE_SIZE_LABELS[layout.size])}</span>` : ''}
                       </button>`
                    : `<span class="flex min-w-0 items-center gap-1.5" title="正文锚定插图保持原位置">
                            <i class="fa-solid fa-file-image shrink-0 text-brand-500"></i>
                            <span class="truncate max-w-[100px]" title="${safeFilenameAttr}">${safeFilename}</span>
                       </span>`;
                listContainer.innerHTML += `
                    <div class="flex items-center space-x-1.5 px-2.5 py-1.5 rounded-lg border bg-white shadow-sm text-xs text-slate-600">
                        ${fileDisplay}
                        <button type="button" onclick="window.insertRegisteredIllustrationAtCursor(${idx})" class="text-slate-400 hover:text-brand-600 transition-all" title="插入到题干当前光标位置" aria-label="插入图片到题干光标位置">
                            <i class="fa-solid fa-arrow-right-to-bracket" aria-hidden="true"></i>
                        </button>
                        <button type="button" onclick="deleteUploadedIllustration(${idx})" class="text-slate-400 hover:text-red-500 transition-all font-semibold pl-1">
                            <i class="fa-solid fa-xmark"></i>
                        </button>
                    </div>
                `;
            });
            if (typeof window.renderContentTikzAssets === 'function') {
                window.renderContentTikzAssets();
            }
            updateIllustrationActions();
        }

        function deleteUploadedIllustration(idx) {
            // We just remove it from active images array
            const deletedPath = uploadedImages[idx];
            uploadedImages.splice(idx, 1);
            renderIllustrationBadges();
            
            // Remove markdown code from editor
            const textarea = document.getElementById('editContent');
            const escapedPath = escapeRegExp(deletedPath);
            // Test/auto-extracted figures use different alt text (插图 /
            // 题目配图 / 选项A), so match the path, not one fixed label.
            textarea.value = textarea.value.replace(new RegExp(`!\\[[^\\]]*\\]\\(${escapedPath}\\)`, 'g'), '');
            textarea.dispatchEvent(new Event('input'));
            
            showToast('插图已移除');
        }

        // 1.5 Image Answer (No OCR) handler
        function uploadAnswerImage(file) {
            if (!file.type.startsWith('image/')) {
                showToast('请上传有效的图片格式！', 'error');
                return;
            }
            
            const formData = new FormData();
            formData.append('file', file);
            const editorSession = EditorState.snapshot();
            
            showToast('正在上传图片解答...', 'info');
            
            fetch('/api/upload', {
                method: 'POST',
                body: formData
            })
            .then(r => r.json())
            .then(data => {
                if (!EditorState.isCurrent(editorSession)) return;
                if (data.status === 'success') {
                    showToast('图片解答上传成功！');
                    insertAnswerImageTag(data.file_path);
                } else {
                    showToast(data.message, 'error');
                }
            })
            .catch(err => {
                if (!EditorState.isCurrent(editorSession)) return;
                showToast('上传图片出错: ' + err, 'error');
            });
        }

        function insertAnswerImageTag(filePath) {
            const textarea = document.getElementById('editAnswerMarkdown');
            const markdownTag = `\n\n![图片解答](${filePath})\n\n`;
            
            const startPos = textarea.selectionStart;
            const endPos = textarea.selectionEnd;
            const originalVal = textarea.value;
            
            textarea.value = originalVal.substring(0, startPos) + markdownTag + originalVal.substring(endPos);
            
            // Dispatch input event to refresh preview
            textarea.dispatchEvent(new Event('input'));
            textarea.focus();
            
            // Put cursor right after inserted image
            const newCursorPos = startPos + markdownTag.length;
            textarea.setSelectionRange(newCursorPos, newCursorPos);
            
            // Sync answer images array & badges
            syncAnswerImagesFromMarkdown();
        }

        function renderAnswerImageBadges() {
            const listContainer = document.getElementById('imageAnswersList');
            if (!listContainer) return;
            
            listContainer.innerHTML = '';
            
            if (uploadedAnswerImages.length === 0) {
                listContainer.innerHTML = '<p id="noImageAnswerPlaceholder" class="text-xs text-slate-400 italic w-full text-center py-2">暂无已上传的图片解答</p>';
                return;
            }
            
            uploadedAnswerImages.forEach((path, idx) => {
                const filename = path.split('/').pop();
                listContainer.innerHTML += `
                    <div class="flex items-center space-x-1.5 px-2.5 py-1.5 rounded-lg border bg-white shadow-sm text-xs text-slate-600">
                        <i class="fa-solid fa-file-image text-brand-500"></i>
                        <span class="truncate max-w-[100px]" title="${filename}">${filename}</span>
                        <button type="button" onclick="deleteUploadedAnswerImage(${idx})" class="text-slate-400 hover:text-red-500 transition-all font-semibold pl-1">
                            <i class="fa-solid fa-xmark"></i>
                        </button>
                    </div>
                `;
            });
        }

        function deleteUploadedAnswerImage(idx) {
            const deletedPath = uploadedAnswerImages[idx];
            const textarea = document.getElementById('editAnswerMarkdown');
            
            // Remove markdown code from editor
            const escaped = escapeRegExp(deletedPath);
            textarea.value = textarea.value.replace(new RegExp(`\\\\!\\\\\\[.*?\\\\\\]\\\\(${escaped}\\\\)`, 'g'), '');
            textarea.value = textarea.value.replace(new RegExp(`\\!\\[.*?\\]\\(${escaped}\\)`, 'g'), '');
            textarea.dispatchEvent(new Event('input'));
            
            showToast('图片解答已从解析中移除');
            
            // Sync badges
            syncAnswerImagesFromMarkdown();
        }

        function syncAnswerImagesFromMarkdown() {
            const val = document.getElementById('editAnswerMarkdown').value || '';
            const regex = /!\[.*?\]\((.*?)\)/g;
            let match;
            const foundImages = [];
            while ((match = regex.exec(val)) !== null) {
                if (match[1] && match[1].includes('/static/uploads/')) {
                    foundImages.push(match[1]);
                }
            }
            uploadedAnswerImages = foundImages;
            renderAnswerImageBadges();
        }

        // 2. OCR Answer screenshot handler
        function updateOcrPlaceholder(type) {
            const getEngineLabel = (val) => {
                if (val === 'siliconflow') {
                    return "SiliconFlow 硅基流动云端";
                } else if (val === 'ali_bailian') {
                    return "阿里百炼";
                }
                return val || "";
            };

            const label = `当前引擎: ${getEngineLabel(systemPreferEngine)}`;

            if (type === 'content') {
                const subText = document.getElementById('contentOcrPlaceholderSub');
                if (subText) {
                    subText.textContent = label;
                }
            } else if (type === 'answer') {
                const subText = document.getElementById('answerOcrPlaceholderSub');
                if (subText) {
                    subText.textContent = label;
                }
            }
        }

        function runOcr(file) {
            if (!file.type.startsWith('image/')) {
                showToast('请上传有效的图片格式！', 'error');
                return;
            }
            
            const ocrDropZone = document.getElementById('ocrDropZone');
            const ocrOutput = document.getElementById('ocrOutputBox');
            const ocrResult = document.getElementById('ocrResultText');
            const ocrConf = document.getElementById('ocrConfBadge');
            
            const previewImg = document.getElementById('ocrPreviewImg');
            const previewContainer = document.getElementById('ocrPreviewContainer');
            const placeholder = document.getElementById('ocrPlaceholder');
            const statusBadge = document.getElementById('ocrStatusBadge');
            const loadingText = document.getElementById('ocrStatusLoadingText');
            
            // Read file to show image preview in the upload area IMMEDIATELY
            const reader = new FileReader();
            reader.onload = (e) => {
                if (previewImg && previewContainer && placeholder) {
                    previewImg.src = e.target.result;
                    placeholder.classList.add('hidden');
                    previewContainer.classList.remove('hidden');
                    
                    if (statusBadge) statusBadge.classList.add('hidden');
                    if (loadingText) loadingText.classList.remove('hidden');
                }
            };
            reader.readAsDataURL(file);
            
            ocrOutput.classList.add('hidden');
            
            // Abort previous running controller if any
            if (answerOcrAbortController) {
                answerOcrAbortController.abort();
            }
            answerOcrAbortController = new AbortController();
            const signal = answerOcrAbortController.signal;
            
            const engine = 'default';
            const skipTikz = document.getElementById('answerOcrSkipTikz') ? document.getElementById('answerOcrSkipTikz').checked : false;
            
            const formData = new FormData();
            formData.append('file', file);
            formData.append('engine', engine);
            formData.append('skip_tikz', skipTikz ? "true" : "false");
            
            fetch('/api/ocr', {
                method: 'POST',
                body: formData,
                signal: signal
            })
            .then(r => r.json())
            .then(data => {
                if (loadingText) loadingText.classList.add('hidden');
                if (statusBadge) {
                    statusBadge.classList.remove('hidden');
                    statusBadge.textContent = '已加载截图预览 (点击可更换图片)';
                }
                
                answerOcrAbortController = null;
                
                if (data.status === 'success') {
                    showToast('OCR 识别成功并已自动填入！');
                    ocrOutput.classList.remove('hidden');
                    ocrResult.textContent = cleanMathOcrText(data.latex);
                    ocrConf.textContent = `置信度: ${(data.confidence * 100).toFixed(1)}%`;
                    
                    if (data.tikz_code) {
                        if (data.tikz_image_path) {
                            if (typeof window.registerAutoAnswerTikzAsset === 'function') {
                                window.registerAutoAnswerTikzAsset({
                                    tikzCode: data.tikz_code,
                                    imagePath: data.tikz_image_path,
                                    referenceImagePath: data.image_path || ''
                                });
                            }
                        }
                    }
                    
                    // Automatically load OCR results into final review editor silently
                    loadToFinalReview('ocr');
                } else {
                    showToast(data.message, 'error');
                }
            })
            .catch(err => {
                if (err.name === 'AbortError') {
                    return; // Gracefully handle manual aborts without error toast
                }
                if (loadingText) loadingText.classList.add('hidden');
                if (statusBadge) {
                    statusBadge.classList.remove('hidden');
                    statusBadge.textContent = '已加载截图预览 (点击可更换图片)';
                }
                
                answerOcrAbortController = null;
                showToast('OCR 识别出错: ' + err, 'error');
            });
        }

        // 2.2 OCR Question Content screenshot handler
        function runContentOcr(file) {
            if (!file.type.startsWith('image/')) {
                showToast('请上传有效的图片格式！', 'error');
                return;
            }
            
            const contentOcrDropZone = document.getElementById('contentOcrDropZone');
            const contentOcrOutput = document.getElementById('contentOcrOutputBox');
            const contentOcrResult = document.getElementById('contentOcrResultText');
            const contentOcrConf = document.getElementById('contentOcrConfBadge');
            
            const previewImg = document.getElementById('contentOcrPreviewImg');
            const previewContainer = document.getElementById('contentOcrPreviewContainer');
            const placeholder = document.getElementById('contentOcrPlaceholder');
            const statusBadge = document.getElementById('contentOcrStatusBadge');
            const loadingText = document.getElementById('contentOcrStatusLoadingText');
            
            // 1. Read file to show image preview in the upload area
            const reader = new FileReader();
            reader.onload = (e) => {
                if (previewImg && previewContainer && placeholder) {
                    previewImg.src = e.target.result;
                    placeholder.classList.add('hidden');
                    previewContainer.classList.remove('hidden');
                    
                    if (statusBadge) statusBadge.classList.add('hidden');
                    if (loadingText) loadingText.classList.remove('hidden');
                }
            };
            reader.readAsDataURL(file);
            
            contentOcrOutput.classList.add('hidden');
            
            // Abort previous running controller if any
            if (contentOcrAbortController) {
                contentOcrAbortController.abort();
            }
            contentOcrAbortController = new AbortController();
            const signal = contentOcrAbortController.signal;
            
            const engine = 'default';
            const skipTikz = document.getElementById('contentOcrSkipTikz') ? document.getElementById('contentOcrSkipTikz').checked : false;
            const extractFigures = document.getElementById('contentOcrExtractFigures')
                ? document.getElementById('contentOcrExtractFigures').checked
                : true;
            
            const formData = new FormData();
            formData.append('file', file);
            formData.append('engine', engine);
            formData.append('skip_tikz', skipTikz ? "true" : "false");
            formData.append('extract_figures', extractFigures ? "true" : "false");
            
            fetch('/api/ocr', {
                method: 'POST',
                body: formData,
                signal: signal
            })
            .then(r => r.json())
            .then(data => {
                if (loadingText) loadingText.classList.add('hidden');
                if (statusBadge) {
                    statusBadge.classList.remove('hidden');
                    statusBadge.textContent = '已加载截图预览 (点击可更换图片)';
                }
                
                contentOcrAbortController = null;
                
                if (data.status === 'success') {
                    showToast('题干 OCR 识别成功并已自动填入！');
                    contentOcrOutput.classList.remove('hidden');

                    // Remember which server-side original the manual cropper
                    // works on.  The auto-cropped preview above is a local
                    // data URL and has no addressable path.
                    if (contentOcrDropZone && data.image_path) {
                        contentOcrDropZone.dataset.ocrImagePath = data.image_path;
                    }
                    const figureActions = document.getElementById('contentOcrFigureActions');
                    if (figureActions) figureActions.classList.remove('hidden');
                    
                    // 1. Clean LaTeX noise, exclamation marks and leading question numbers
                    const cleanLatex = cleanMathOcrText(data.latex);
                    contentOcrResult.textContent = cleanLatex;
                    contentOcrConf.textContent = `置信度: ${(data.confidence * 100).toFixed(1)}%`;

                    // 2. Auto-extracted original figures (cropped server-side)
                    registerContentFigurePaths(data.figure_paths);
                    renderContentFigureHint(data);
                    
                    if (data.tikz_code) {
                        if (data.tikz_image_path) {
                            if (typeof window.registerAutoContentTikzAsset === 'function') {
                                window.registerAutoContentTikzAsset({
                                    tikzCode: data.tikz_code,
                                    imagePath: data.tikz_image_path,
                                    referenceImagePath: data.image_path || ''
                                });
                            } else if (typeof renderIllustrationBadges === 'function') {
                                renderIllustrationBadges();
                            }
                        }
                    }
                    

                    
                    // 2. Automatically load results into the persistent content editor
                    loadToContentEditor('ocr');

                    // 3. Let DeepSeek fill 题型 / 难度 / 大纲 right away so the
                    // teacher only has to correct what is wrong (never blocks OCR).
                    const autoMetaToggle = document.getElementById('contentOcrAutoMeta');
                    if ((!autoMetaToggle || autoMetaToggle.checked)
                        && typeof window.autoFillEditorMetadataFromAI === 'function') {
                        setTimeout(() => window.autoFillEditorMetadataFromAI(), 0);
                    }
                } else {
                    showToast(data.message, 'error');
                }
            })
            .catch(err => {
                if (err.name === 'AbortError') {
                    return; // Gracefully handle manual aborts without error toast
                }
                if (loadingText) loadingText.classList.add('hidden');
                if (statusBadge) {
                    statusBadge.classList.remove('hidden');
                    statusBadge.textContent = '已加载截图预览 (点击可更换图片)';
                }
                
                contentOcrAbortController = null;
                showToast('题干 OCR 识别出错: ' + err, 'error');
            });
        }

        // ----------------- 原题配图：自动截取结果与手动框选 -----------------
        // 自动截取由 /api/ocr 完成：模型定位配图后，后端直接从上传原图上裁图。
        // 自动结果不准时，老师可以在同一张原图上手动画框，不用再截图上传一次。
        let figureCropState = null;

        function registerContentFigurePaths(paths) {
            const list = Array.isArray(paths) ? paths : [];
            let added = 0;
            if (!Array.isArray(uploadedImages)) uploadedImages = [];
            list.forEach(rawPath => {
                const safePath = window.MathBankSafe.safeImageUrl(rawPath);
                if (!safePath) return;
                if (!uploadedImages.includes(safePath)) {
                    uploadedImages.push(safePath);
                    added += 1;
                }
            });
            if (added && typeof renderIllustrationBadges === 'function') {
                renderIllustrationBadges();
            }
            return added;
        }

        function renderContentFigureHint(data) {
            const hint = document.getElementById('contentOcrFigureHint');
            if (!hint) return;
            const count = Array.isArray(data.figure_paths) ? data.figure_paths.length : 0;
            const pending = Math.max(0, Number(data.figure_placeholders) || 0);
            let text = '';
            if (count > 0) {
                text = `已自动从原图截取 ${count} 张配图并插入题干。范围不合适时点「框选配图」重新截取。`;
            } else if (pending > 0) {
                text = `识别到 ${pending} 处配图位置，但没能自动截下来；请点「框选配图」在原图上手动框选。`;
            }
            if (count > 0 && pending > 0) {
                text += ` 另有 ${pending} 处配图待补。`;
            }
            hint.textContent = text;
            hint.classList.toggle('hidden', !text);
        }

        function insertContentFigureMarkdown(path) {
            const textarea = document.getElementById('editContent');
            const safePath = window.MathBankSafe.safeImageUrl(path);
            if (!textarea || !safePath) return false;
            const tag = `![题目配图](${safePath})`;
            const marker = /\[插图待补\s*[:：]\s*图\s*\d*\s*\]/;
            if (marker.test(textarea.value)) {
                textarea.value = textarea.value.replace(marker, tag);
            } else {
                const value = textarea.value;
                const needsBreak = value.trim() && !/\n\s*$/.test(value);
                textarea.value = value + (needsBreak ? '\n\n' : '') + tag + '\n';
            }
            textarea.dispatchEvent(new Event('input'));
            return true;
        }

        function figureCropElements() {
            return {
                modal: document.getElementById('figureCropModal'),
                stage: document.getElementById('figureCropStage'),
                img: document.getElementById('figureCropImage'),
                rect: document.getElementById('figureCropRect'),
                hint: document.getElementById('figureCropHint'),
                confirm: document.getElementById('figureCropConfirmBtn')
            };
        }

        function resetFigureCropSelection() {
            const els = figureCropElements();
            if (els.rect) {
                els.rect.classList.add('hidden');
                els.rect.style.width = '0px';
                els.rect.style.height = '0px';
            }
            if (els.confirm) els.confirm.disabled = true;
            if (els.hint) els.hint.textContent = '尚未选择区域';
            if (figureCropState) {
                figureCropState.dragging = false;
                figureCropState.hasSelection = false;
            }
        }

        function updateFigureCropRect(x, y) {
            if (!figureCropState) return;
            const els = figureCropElements();
            if (!els.rect) return;
            figureCropState.currentX = x;
            figureCropState.currentY = y;
            const left = Math.min(figureCropState.startX, x);
            const top = Math.min(figureCropState.startY, y);
            const width = Math.abs(x - figureCropState.startX);
            const height = Math.abs(y - figureCropState.startY);
            els.rect.style.left = `${left}px`;
            els.rect.style.top = `${top}px`;
            els.rect.style.width = `${width}px`;
            els.rect.style.height = `${height}px`;
            els.rect.classList.remove('hidden');
        }

        function bindFigureCropPointerEvents() {
            const els = figureCropElements();
            if (!els.stage || els.stage.dataset.cropBound === '1') return;
            els.stage.dataset.cropBound = '1';

            const stagePoint = (event) => {
                const rect = els.stage.getBoundingClientRect();
                return {
                    x: Math.max(0, Math.min(event.clientX - rect.left, rect.width)),
                    y: Math.max(0, Math.min(event.clientY - rect.top, rect.height)),
                    width: rect.width,
                    height: rect.height
                };
            };

            els.stage.addEventListener('pointerdown', (event) => {
                if (!figureCropState) return;
                if (event.pointerType === 'mouse' && event.button !== 0) return;
                event.preventDefault();
                const point = stagePoint(event);
                figureCropState.dragging = true;
                figureCropState.startX = point.x;
                figureCropState.startY = point.y;
                updateFigureCropRect(point.x, point.y);
                try { els.stage.setPointerCapture(event.pointerId); } catch (_) {}
            });

            els.stage.addEventListener('pointermove', (event) => {
                if (!figureCropState || !figureCropState.dragging) return;
                event.preventDefault();
                const point = stagePoint(event);
                updateFigureCropRect(point.x, point.y);
            });

            const finishSelection = (event) => {
                if (!figureCropState || !figureCropState.dragging) return;
                figureCropState.dragging = false;
                try { els.stage.releasePointerCapture(event.pointerId); } catch (_) {}
                const rect = els.stage.getBoundingClientRect();
                const width = Math.abs(figureCropState.currentX - figureCropState.startX);
                const height = Math.abs(figureCropState.currentY - figureCropState.startY);
                if (width < 12 || height < 12) {
                    resetFigureCropSelection();
                    return;
                }
                figureCropState.hasSelection = true;
                if (els.confirm) els.confirm.disabled = false;
                if (els.hint) {
                    els.hint.textContent = `已选择 ${(width / rect.width * 100).toFixed(0)}% × ${(height / rect.height * 100).toFixed(0)}% 区域`;
                }
            };
            els.stage.addEventListener('pointerup', finishSelection);
            els.stage.addEventListener('pointercancel', () => {
                if (!figureCropState) return;
                figureCropState.dragging = false;
                resetFigureCropSelection();
            });
        }

        function openContentFigureCropper() {
            const dropZone = document.getElementById('contentOcrDropZone');
            const rawPath = dropZone && dropZone.dataset ? (dropZone.dataset.ocrImagePath || '') : '';
            const safePath = window.MathBankSafe.safeImageUrl(rawPath);
            if (!safePath) {
                showToast('请先上传并识别题目图片，再框选配图', 'error');
                return;
            }
            const els = figureCropElements();
            if (!els.modal || !els.stage || !els.img) return;

            figureCropState = {
                imagePath: rawPath,
                dragging: false,
                hasSelection: false,
                startX: 0,
                startY: 0,
                currentX: 0,
                currentY: 0
            };
            els.img.onload = () => {
                // Let the stage wrap the rendered image exactly so pointer
                // percentages map 1:1 onto the original pixels.
                els.stage.style.width = `${els.img.clientWidth}px`;
                els.stage.style.height = `${els.img.clientHeight}px`;
                resetFigureCropSelection();
            };
            els.img.src = safePath;
            bindFigureCropPointerEvents();
            els.modal.classList.remove('hidden');
            els.modal.classList.add('flex');
            window.MathBankModal.open(els.modal, { onEscape: closeFigureCropModal });
        }

        function closeFigureCropModal() {
            const els = figureCropElements();
            if (!els.modal) return;
            window.MathBankModal.close(els.modal);
            els.modal.classList.add('hidden');
            els.modal.classList.remove('flex');
            if (els.img) els.img.src = '';
            figureCropState = null;
        }

        function submitFigureCrop() {
            if (!figureCropState || !figureCropState.hasSelection) return;
            const els = figureCropElements();
            if (!els.stage) return;
            const rect = els.stage.getBoundingClientRect();
            if (rect.width <= 0 || rect.height <= 0) return;
            const xmin = Math.min(figureCropState.startX, figureCropState.currentX) / rect.width * 100;
            const xmax = Math.max(figureCropState.startX, figureCropState.currentX) / rect.width * 100;
            const ymin = Math.min(figureCropState.startY, figureCropState.currentY) / rect.height * 100;
            const ymax = Math.max(figureCropState.startY, figureCropState.currentY) / rect.height * 100;
            const box = [xmin, ymin, xmax, ymax].map(value => Math.round(value * 100) / 100);

            const confirmBtn = els.confirm;
            const originalLabel = confirmBtn ? confirmBtn.textContent : '';
            if (confirmBtn) {
                confirmBtn.disabled = true;
                confirmBtn.textContent = '正在截取...';
            }

            fetch('/api/ocr/figure-crop', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ image_path: figureCropState.imagePath, box })
            })
            .then(response => response.json().then(data => ({ ok: response.ok, data })))
            .then(({ ok, data }) => {
                if (!ok || !data || data.status !== 'success') {
                    throw new Error((data && data.message) || '截取失败');
                }
                registerContentFigurePaths([data.figure_path]);
                insertContentFigureMarkdown(data.figure_path);
                showToast('配图已截取并插入题干');
                closeFigureCropModal();
            })
            .catch(error => {
                if (confirmBtn) {
                    confirmBtn.disabled = false;
                    confirmBtn.textContent = originalLabel || '截取并插入';
                }
                showToast('截取配图失败: ' + error.message, 'error');
            });
        }

        // Switch Question Content workflow tab - Apple Glass Style
        function switchContentTab(tabId) {
            const tabs = ['ocr', 'manual'];
            tabs.forEach(t => {
                const btn = document.getElementById(`contentTabBtn-${t}`);
                const content = document.getElementById(`contentTabContent-${t}`);

                if (t === tabId) {
                    btn.className = "glass-tab-item active flex-1 py-2 px-3 rounded-lg font-medium text-xs flex items-center justify-center space-x-1.5 text-brand-600";
                    content.classList.remove('hidden');
                } else {
                    btn.className = "glass-tab-item flex-1 py-2 px-3 rounded-lg font-medium text-xs flex items-center justify-center space-x-1.5 text-slate-600";
                    content.classList.add('hidden');
                }
            });
        }

        // Load content OCR result into the persistent editor textarea
        function loadToContentEditor(source, isAppend = false) {
            const textarea = document.getElementById('editContent');
            let contentToImport = '';
            
            if (source === 'ocr') {
                contentToImport = document.getElementById('contentOcrResultText').textContent;
                
                // 1. Auto-detect if it's a choice question with options A, B, C, D
                const hasA = /[\s,，、]*\bA(?:[\.\s、，．]+|\b|\))/i.test(contentToImport);
                const hasB = /[\s,，、]*\bB(?:[\.\s、，．]+|\b|\))/i.test(contentToImport);
                const hasC = /[\s,，、]*\bC(?:[\.\s、，．]+|\b|\))/i.test(contentToImport);
                const hasD = /[\s,，、]*\bD(?:[\.\s、，．]+|\b|\))/i.test(contentToImport);
                
                if (hasA && hasB && hasC && hasD) {
                    const editQType = document.getElementById('editQType');
                    if (editQType) {
                        editQType.value = 'single_choice';
                        // Trigger change listener to update paper badges immediately
                        editQType.dispatchEvent(new Event('change'));
                    }
                }
                
                // 2. Automatically format the OCR content to break choice options onto separate lines beautifully
                contentToImport = formatQuestionContent(contentToImport);
            }
            
            if (!contentToImport.trim()) {
                showToast('导入内容为空！', 'error');
                return;
            }
            
            if (isAppend) {
                if (textarea.value.trim()) {
                    textarea.value += '\n' + contentToImport;
                } else {
                    textarea.value = contentToImport;
                }
            } else {
                if (textarea.value.trim()) {
                    const replace = confirm('题干编辑框中已有内容，点击"确定"将覆盖替换，点击"取消"将追加在后面。');
                    if (replace) {
                        textarea.value = contentToImport;
                    } else {
                        textarea.value += '\n' + contentToImport;
                    }
                } else {
                    textarea.value = contentToImport;
                }
            }
            
            // Refresh previews
            textarea.dispatchEvent(new Event('input'));
            showToast('已载入至题干编辑框！');
            if (typeof window.extractTikzCodeFromTextarea === 'function') {
                window.extractTikzCodeFromTextarea('editContent');
            }
        }

        // Clear OCR image preview and OCR result box
        function clearContentOcrPreview() {
            const previewContainer = document.getElementById('contentOcrPreviewContainer');
            const placeholder = document.getElementById('contentOcrPlaceholder');
            const previewImg = document.getElementById('contentOcrPreviewImg');
            const contentOcrOutput = document.getElementById('contentOcrOutputBox');
            
            if (previewContainer && placeholder && previewImg && contentOcrOutput) {
                previewImg.src = '';
                previewContainer.classList.add('hidden');
                placeholder.classList.remove('hidden');
                contentOcrOutput.classList.add('hidden');
            }
            const dropZone = document.getElementById('contentOcrDropZone');
            if (dropZone && dropZone.dataset) {
                delete dropZone.dataset.ocrImagePath;
            }
            const figureActions = document.getElementById('contentOcrFigureActions');
            if (figureActions) figureActions.classList.add('hidden');
            const figureHint = document.getElementById('contentOcrFigureHint');
            if (figureHint) {
                figureHint.textContent = '';
                figureHint.classList.add('hidden');
            }
        }

        // Clear Answer OCR image preview and result box
        function clearOcrPreview() {
            const previewContainer = document.getElementById('ocrPreviewContainer');
            const placeholder = document.getElementById('ocrPlaceholder');
            const previewImg = document.getElementById('ocrPreviewImg');
            const ocrOutput = document.getElementById('ocrOutputBox');
            
            if (previewContainer && placeholder && previewImg && ocrOutput) {
                previewImg.src = '';
                previewContainer.classList.add('hidden');
                placeholder.classList.remove('hidden');
                ocrOutput.classList.add('hidden');
            }
        }

        // Lightbox Zoom Functions
        function zoomImage(src) {
            const lightbox = document.getElementById('imageLightbox');
            const lightboxImg = document.getElementById('lightboxImg');
            if (lightbox && lightboxImg) {
                lightboxImg.src = src;
                lightbox.classList.remove('hidden');
                window.MathBankModal.open(lightbox, { onEscape: closeLightbox });
                // Force reflow for transitions
                lightbox.offsetHeight;
                lightbox.classList.remove('opacity-0');
                lightboxImg.classList.remove('scale-95');
                lightboxImg.classList.add('scale-100');
            }
        }

        function closeLightbox() {
            const lightbox = document.getElementById('imageLightbox');
            const lightboxImg = document.getElementById('lightboxImg');
            if (lightbox && lightboxImg) {
                window.MathBankModal.close(lightbox);
                lightbox.classList.add('opacity-0');
                lightboxImg.classList.remove('scale-100');
                lightboxImg.classList.add('scale-95');
                setTimeout(() => {
                    lightbox.classList.add('hidden');
                    lightboxImg.src = '';
                }, 300);
            }
        }

        // Quick math inserting helper
        function insertContentHelper(code) {
            const textarea = document.getElementById('editContent');
            const startPos = textarea.selectionStart;
            const endPos = textarea.selectionEnd;
            const originalVal = textarea.value;
            
            textarea.value = originalVal.substring(0, startPos) + code + originalVal.substring(endPos);
            textarea.dispatchEvent(new Event('input'));
            textarea.focus();
            
            const newCursorPos = startPos + code.length;
            textarea.setSelectionRange(newCursorPos, newCursorPos);
        }

        // Toggle thinking style micro-interactions
        function toggleThinkingStyle() {
            const toggle = document.getElementById('aiThinkingToggle');
            const icon = document.getElementById('thinkingIcon');
            const label = document.getElementById('thinkingLabel');
            if (toggle.checked) {
                icon.className = "fa-solid fa-brain text-brand-500 animate-pulse";
                label.textContent = "深度思考";
            } else {
                icon.className = "fa-solid fa-bolt text-amber-500";
                label.textContent = "极速解答";
            }
        }

        // 3. AI Intelligent Solve handler
        function triggerAISolve() {
            const content = document.getElementById('editContent').value;
            const qtype = document.getElementById('editQType').value;
            const customPrompt = document.getElementById('aiCustomPrompt').value;
            
            // Use globally configured preferred solve model
            const model = typeof systemPreferSolveModel !== 'undefined' ? systemPreferSolveModel : 'deepseek-v4-pro';
            const thinkingToggle = document.getElementById('aiThinkingToggle');
            const thinking = (thinkingToggle && thinkingToggle.checked) ? 'enabled' : 'disabled';
            
            if (!content.trim()) {
                showToast('请先在上方输入题干内容，AI需要读取题干生成解答步骤！', 'error');
                return;
            }
            
            const btn = document.getElementById('aiSolveBtn');
            const loader = document.getElementById('aiLoadingIndicator');
            const outputBox = document.getElementById('aiOutputBox');
            const resultBox = document.getElementById('aiResultText');
            const loadingText = document.getElementById('aiLoadingText');
            
            const ocrResultTextEl = document.getElementById('ocrResultText');
            const ocrResult = ocrResultTextEl ? ocrResultTextEl.textContent.trim() : '';

            // Set dynamic loading explanation depending on thinking mode and model
            let modelFriendly = model.includes('/') ? model.split('/').pop() : model;

            if (ocrResult) {
                if (thinking === 'enabled') {
                    loadingText.textContent = `${modelFriendly} 正在结合题干与 OCR 结果进行深度思考并构建 LaTeX 解析... (大约需要 15-90 秒)`;
                } else {
                    loadingText.textContent = `${modelFriendly} 正在结合题干与 OCR 结果极速生成 LaTeX 解析... (预计 3-10 秒)`;
                }
            } else {
                if (thinking === 'enabled') {
                    loadingText.textContent = `${modelFriendly} 正在进行深度思考并构建 LaTeX 解析步骤... (思考与生成可能需要 15-90 秒，请耐心等待)`;
                } else {
                    loadingText.textContent = `${modelFriendly} 正在极速生成简要 LaTeX 解析步骤... (预计 3-10 秒即可完成，请稍后)`;
                }
            }
            
            btn.disabled = true;
            btn.classList.add('opacity-50', 'pointer-events-none');
            loader.classList.remove('hidden');
            outputBox.classList.add('hidden');
            
            // Initialize progress bar
            const progressBar = document.getElementById('aiSolveProgressBar');
            if (progressBar) {
                progressBar.style.width = '0%';
            }
            
            const formData = new FormData();
            formData.append('content', content);
            formData.append('question_type', qtype);
            formData.append('ocr_result', ocrResult);
            formData.append('custom_prompt', customPrompt);
            formData.append('thinking', thinking);
            formData.append('model', model);
            formData.append('stream', 'true'); // Opt-in to real-time streaming
            
            abortActiveAiSolve();
            const editorSnapshot = EditorState.snapshot();
            const requestSequence = ++aiSolveRequestSequence;
            const requestController = new AbortController();
            aiSolveAbortController = requestController;

            const requestIsCurrent = () => isAiSolveRequestCurrent(
                requestSequence,
                requestController,
                editorSnapshot
            );

            const finishCurrentRequest = (resetProgress = false) => {
                if (!requestIsCurrent()) return false;
                aiSolveAbortController = null;
                if (aiSolveCompletionTimer) {
                    clearTimeout(aiSolveCompletionTimer);
                    aiSolveCompletionTimer = null;
                }
                resetAiSolveUi(resetProgress);
                return true;
            };
            
            fetch('/api/ai/solve', {
                method: 'POST',
                body: formData,
                signal: requestController.signal
            })
            .then(response => {
                if (!requestIsCurrent()) return;
                if (!response.ok) {
                    throw new Error(`HTTP ${response.status}`);
                }
                if (progressBar) progressBar.style.width = '3%';
                
                const reader = response.body.getReader();
                const decoder = new TextDecoder('utf-8');
                let buffer = '';
                let accumulatedSolution = '';
                let accumulatedReasoning = '';
                
                function read() {
                    return reader.read().then(({ done, value }) => {
                        if (!requestIsCurrent()) return;
                        if (done) {
                            throw new Error('AI 流式响应意外中断');
                        }
                        
                        buffer += decoder.decode(value, { stream: true });
                        const lines = buffer.split('\n');
                        buffer = lines.pop(); // Keep last incomplete line
                        
                        for (const line of lines) {
                            const trimmed = line.trim();
                            if (trimmed.startsWith('data:')) {
                                try {
                                    const eventData = JSON.parse(trimmed.slice(5).trim());
                                    if (!requestIsCurrent()) return;
                                    if (eventData.status === 'processing') {
                                        if (eventData.reasoning) {
                                            accumulatedReasoning += eventData.reasoning;
                                            const rCount = eventData.reasoning_count || 0;
                                            const rPct = Math.min(50, rCount * 0.08); // Up to 50%
                                            if (progressBar) progressBar.style.width = `${3 + rPct}%`;
                                            if (loadingText) {
                                                loadingText.textContent = `${modelFriendly} 正在进行深度推理思考 (已生成 ${rCount} 个 Token)...`;
                                            }
                                        }
                                        if (eventData.content) {
                                            accumulatedSolution += eventData.content;
                                            const cCount = eventData.content_count || 0;
                                            const rCount = eventData.reasoning_count || 0;
                                            let pct = 3;
                                            if (rCount > 0) {
                                                const rPct = Math.min(50, rCount * 0.08);
                                                const cPct = Math.min(45, cCount * 0.05);
                                                pct += rPct + cPct;
                                            } else {
                                                pct += Math.min(92, cCount * 0.08);
                                            }
                                            if (progressBar) progressBar.style.width = `${pct}%`;
                                            if (loadingText) {
                                                loadingText.textContent = `${modelFriendly} 正在生成 LaTeX 解析步骤 (已输出 ${cCount} 个 Token)...`;
                                            }
                                        }
                                    } else if (eventData.status === 'error') {
                                        return Promise.reject(new Error(eventData.message || 'AI 服务返回错误'));
                                    } else if (eventData.status === 'done') {
                                        if (progressBar) progressBar.style.width = '100%';
                                        aiSolveCompletionTimer = setTimeout(() => {
                                            aiSolveCompletionTimer = null;
                                            // The editor can change during the 300ms
                                            // completion animation. Recheck before
                                            // touching either result field.
                                            if (!requestIsCurrent()) return;
                                            outputBox.classList.remove('hidden');
                                            
                                            let finalOutput = '';
                                            if (accumulatedReasoning.trim()) {
                                                finalOutput += `【深度思考推理过程】\n${accumulatedReasoning.trim()}\n\n【参考解析】\n`;
                                            }
                                            finalOutput += accumulatedSolution;
                                            resultBox.textContent = finalOutput;
                                            
                                            loadToFinalReview('ai');
                                            showToast('AI 解析生成成功！');
                                            finishCurrentRequest();
                                        }, 300);
                                        return;
                                    }
                                } catch (e) {
                                    console.error('Failed to parse SSE line:', line, e);
                                }
                            }
                        }
                        return read();
                    });
                }
                
                return read();
            })
            .catch(err => {
                // A superseded request must not clear or re-enable the controls
                // owned by the new request.
                if (!requestIsCurrent()) return;
                finishCurrentRequest(true);
                if (err.name !== 'AbortError') {
                    showToast('AI 生成解析出错: ' + err.message, 'error');
                }
            });
        }

        // Import Tab results into persistent Final Review Textbox
        function loadToFinalReview(source) {
            const finalEdit = document.getElementById('editAnswerMarkdown');
            let contentToImport = '';
            
            if (source === 'ai') {
                contentToImport = document.getElementById('aiResultText').textContent;
                // Exclude reasoning block from importing into the final review editor
                if (contentToImport.includes('【参考解析】')) {
                    const parts = contentToImport.split('【参考解析】');
                    contentToImport = parts[1] || parts[0];
                }
            } else if (source === 'ocr') {
                contentToImport = document.getElementById('ocrResultText').textContent;
            }
            
            // Clean up LaTeX spacing, formula noise and leading question numbers
            if (source === 'ai' || source === 'ocr') {
                contentToImport = cleanMathOcrText(contentToImport);
            }
            
            if (!contentToImport.trim()) {
                showToast('导入内容为空！', 'error');
                return;
            }
            
            // Ask user whether to replace or append if there is already content
            if (finalEdit.value.trim()) {
                const replace = confirm('终审编辑框中已有内容，点击"确定"将替换已有内容，点击"取消"将追加在后面。');
                if (replace) {
                    finalEdit.value = contentToImport;
                } else {
                    finalEdit.value += '\n\n' + contentToImport;
                }
            } else {
                finalEdit.value = contentToImport;
            }
            
            // Refresh preview
            finalEdit.dispatchEvent(new Event('input'));
            showToast('已成功载入至终审编辑框！');
            if (typeof window.extractTikzCodeFromTextarea === 'function') {
                window.extractTikzCodeFromTextarea('editAnswerMarkdown');
            }
        }

        // Clear Draft
