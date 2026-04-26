/* Populates the Price Volatility card on product-detail pages.
 * Reads the sneaker identity from <body data-sneaker-name="..."> or
 * falls back to the product-header <h1>. Prefers /api/volatility (live
 * from SQLite) and falls back to volatility.json (pre-computed static
 * dump) so the page works even without the Flask server. */
(() => {
    // Each source returns either a single-card payload or a lookup table
    // (the static JSON). The loader below handles both shapes.
    const DATA_SOURCES = [
        { url: (n) => `/api/volatility?sneaker_name=${encodeURIComponent(n)}`, lookup: false },
        { url: (n) => `/api/volatility?q=${encodeURIComponent(n)}`,            lookup: false },
        { url: () => 'volatility.json',                                         lookup: true  },
    ];

    const card = document.getElementById('volatility-card');
    if (!card) return;

    const explanationEl = card.querySelector('.volatility-explanation');
    const labelEl = card.querySelector('.volatility-label');
    const varianceEl = card.querySelector('.volatility-variance');
    const dots = card.querySelectorAll('.volatility-dots .dot');

    function sneakerName() {
        const fromBody = document.body.dataset.sneakerName;
        if (fromBody) return fromBody.trim();
        const h1 = document.querySelector('.product-info-section .product-header h1, #product-detail h1');
        return (h1?.textContent || '').trim();
    }

    function applyState(label, cvPct, explanation, dotCount) {
        card.dataset.state = (label || 'unknown').toLowerCase();
        card.classList.remove('volatility-loading');
        if (explanationEl) explanationEl.textContent = explanation || '';
        if (labelEl) labelEl.textContent = label || '—';
        if (varianceEl) {
            varianceEl.textContent = cvPct != null ? `${cvPct.toFixed(1)}% variance` : '— variance';
        }
        const filled = Math.max(0, Math.min(5, Number(dotCount) || 0));
        dots.forEach((dot, idx) => {
            dot.classList.toggle('filled', idx < filled);
        });
    }

    function applyInsufficient(message) {
        applyState('N/A', null, message || 'Not enough sales to compute volatility.', 0);
        card.dataset.state = 'insufficient';
    }

    async function tryFetch(url) {
        const resp = await fetch(url, { cache: 'no-store' });
        if (!resp.ok) throw new Error(`${url} -> ${resp.status}`);
        return resp.json();
    }

    async function load() {
        const name = sneakerName();
        if (!name) {
            applyInsufficient('Volatility unavailable for this listing.');
            return;
        }

        let data = null;
        for (const source of DATA_SOURCES) {
            try {
                const payload = await tryFetch(source.url(name));
                if (!payload) continue;
                if (source.lookup) {
                    // volatility.json shape: { entries: { "sneaker-name": {...} } }
                    const entry = payload.entries?.[name.toLowerCase()];
                    if (entry) { data = entry; break; }
                } else if (payload.status || payload.volatility_label) {
                    data = payload;
                    break;
                }
            } catch (_) { /* try next source */ }
        }

        if (!data) {
            applyInsufficient('Volatility data unavailable.');
            return;
        }

        if (data.status === 'insufficient_data') {
            applyInsufficient(data.message);
            return;
        }

        applyState(
            data.volatility_label,
            data.coef_variation_pct,
            data.explanation,
            data.dots,
        );
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', load);
    } else {
        load();
    }
})();
