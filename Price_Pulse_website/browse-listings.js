/* Appends product cards for user-published listings onto the Browse
 * grid. Reads /api/listings/browse which aggregates the `listings`
 * table by sneaker (lowest/highest/average listing price + count).
 *
 * Only renders cards for sneakers that aren't already on the page via
 * the hardcoded <a class="product-card-link"> entries in index.html,
 * so we don't duplicate the existing 24 curated cards.
 */
(() => {
    const API_URL = '/api/listings/browse';

    function normalise(name) {
        return String(name || '').trim().toLowerCase().replace(/[^a-z0-9]/g, '');
    }

    // Build a set of sneaker identifiers already on the page so we don't
    // duplicate hardcoded cards when their sneaker has active listings.
    function collectExistingNames() {
        const existing = new Set();
        document.querySelectorAll('.products-grid .product-card-link').forEach(link => {
            const card = link.querySelector('.product-card');
            if (!card) return;
            const model = card.querySelector('h4')?.textContent || '';
            const colour = card.querySelector('.colorway')?.textContent || '';
            existing.add(normalise(model));
            existing.add(normalise(model + ' ' + colour));
        });
        return existing;
    }

    function fmt(value) {
        if (value == null || Number.isNaN(Number(value))) return '—';
        return '£' + Math.round(Number(value)).toLocaleString();
    }

    // Minimal card that matches the existing .product-card markup closely
    // enough to inherit styles and participate in the filter/search logic
    // in script.js (which keys off .brand text, h4 text, .colorway text,
    // .price text).
    function buildCard(card) {
        const link = document.createElement('a');
        link.className = 'product-card-link user-listing-card';
        // We route all user-added cards through product-detail.html,
        // which has been updated to read ?name= and repoint its
        // prediction / chart / volatility pipeline at that sneaker.
        link.href = 'product-detail.html?name=' + encodeURIComponent(card.sneaker_name);
        link.dataset.brand = card.brand || '';
        link.dataset.userListing = '1';

        // Show the uploaded image if the seller attached one when they
        // created the listing; otherwise fall back to the generic
        // "Seller Listing" placeholder tile so the card still has a
        // visible header area.
        const imageMarkup = card.image_path
            ? `<img src="${escapeHtml(card.image_path)}" alt="${escapeHtml(card.display_name || card.model_name || '')}">`
            : `<div class="product-card-placeholder" aria-hidden="true">
                   <i class="bi bi-bag"></i>
                   <span>Seller Listing</span>
               </div>`;

        link.innerHTML = `
            <div class="product-card">
                ${imageMarkup}
                <p class="brand">${escapeHtml(card.brand || '')}</p>
                <h4>${escapeHtml(card.model_name || card.display_name)}</h4>
                <p class="colorway">${escapeHtml(card.colourway || '')}</p>
                <p class="lowest-ask">Lowest Ask</p>
                <div class="price-row">
                    <span class="price">${fmt(card.min_listing_price)}</span>
                    <span class="price-change up">📊 ${card.active_listings} listed</span>
                </div>
                <p class="market-data">📊 Marketplace</p>
                <div class="range-row">
                    <p>Active Listings</p>
                    <p class="range">${fmt(card.min_listing_price)} → ${fmt(card.max_listing_price)}</p>
                    <p class="avg">Avg: ${fmt(card.avg_listing_price)}</p>
                </div>
                <button class="prediction-btn">View listing</button>
            </div>
        `;
        return link;
    }

    function escapeHtml(v) {
        return String(v || '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    async function load() {
        const grid = document.querySelector('.products-grid');
        if (!grid) return;

        let payload;
        try {
            const resp = await fetch(API_URL, { cache: 'no-store' });
            if (!resp.ok) return;
            payload = await resp.json();
        } catch (_) {
            return; // Flask offline — leave the page as-is.
        }

        const cards = Array.isArray(payload?.cards) ? payload.cards : [];
        if (!cards.length) return;

        const existing = collectExistingNames();

        // Prepend so the most recently added listings appear first (the
        // endpoint already orders by last_listing_id DESC).
        let inserted = 0;
        const firstStatic = grid.querySelector('.product-card-link');
        cards.forEach(card => {
            // Skip sneakers that no seller has uploaded an image for — the
            // "Seller Listing" placeholder tile looks broken next to the
            // hardcoded cards that all have real photos. A seller listing
            // only earns a Browse card once at least one of its listings
            // has an image_path.
            if (!card.image_path) return;
            const matchKey = normalise(card.model_name || card.display_name);
            const matchKeyWithColour = normalise(card.display_name);
            if (existing.has(matchKey) || existing.has(matchKeyWithColour)) {
                return; // sneaker already has a hardcoded card
            }
            const el = buildCard(card);
            if (firstStatic) {
                grid.insertBefore(el, firstStatic);
            } else {
                grid.appendChild(el);
            }
            inserted += 1;
        });

        if (inserted > 0) {
            // Nudge script.js to re-scan the grid so filters/sort pick up
            // the new cards. Re-dispatching 'input' on the search box is
            // the lightest trigger for its internal filter pipeline.
            const searchInput = document.getElementById('search-input');
            searchInput?.dispatchEvent(new Event('input', { bubbles: true }));
        }
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', load);
    } else {
        load();
    }
})();
