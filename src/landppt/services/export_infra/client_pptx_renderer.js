async function exportSavedSlidesToPptx(count, slideNotes, rules) {
    const iconRules = sanitizeIconExportRules(rules);
    const iframe = document.createElement('iframe');
    iframe.name = 'pptx-slide';
    iframe.style.cssText = 'width:1280px;height:720px;border:0;position:absolute;inset:0';
    document.body.appendChild(iframe);

    async function* slideElements() {
        for (let index = 0; index < count; index++) {
            await new Promise((resolve, reject) => {
                const timer = setTimeout(() => reject(new Error(`Slide ${index + 1} did not load`)), 15000);
                iframe.onload = () => {
                    clearTimeout(timer);
                    resolve();
                };
                iframe.src = `/slide/${index}`;
            });
            const doc = iframe.contentDocument;
            if (!doc?.body || doc.location.pathname !== `/slide/${index}`) {
                throw new Error(`Could not render slide ${index + 1}`);
            }
            await waitForDocumentFontsReady(doc, 1400);
            await waitForDocumentImagesReady(doc, 3200);
            await waitForFormulaRenderReady(doc, 2400);
            await waitForCanvasPaintReady(doc, 2600);
            await prepareClientExportDynamicResources(doc, { imageTimeoutMs: 3200 });
            settleCssAnimationsToFinalState(doc);
            await waitForAnimationFrames(doc.defaultView, 1);
            tagFormulaNodesForExport(doc.body);
            yield doc.body;
        }
    }

    try {
        await window.domToPptx.exportToPptx(slideElements(), {
            fileName: 'slides.pptx',
            autoEmbedFonts: true,
            svgAsVector: false,
            slideNotes,
            iconRules,
        });
    } finally {
        iframe.remove();
    }
}
