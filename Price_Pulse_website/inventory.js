document.addEventListener('DOMContentLoaded', () => {
    const tableBody = document.querySelector('.inv-table tbody');
    if (!tableBody) return;

    const sellerName = (localStorage.getItem('userName') || 'SneakerVault').trim().toLowerCase();
    const storageKey = 'sellerInventoryData:' + sellerName;

    // ── DB-backed listings index ─────────────────────────────────────────
    // Inventory was originally a localStorage-only UI. We now also push
    // every Increase Stock / Update Price into the listings table so
    // the change shows up on the public detail page (e.g. the seller
    // card's "X items in stock" line). The map is keyed by
    // sneaker_name(lowercase) → { sizeMap: { size → listing }, all: [] }.
    // For inventory rows the seller doesn't yet own a DB listing for, the
    // catalog map gives us a sneaker_id so the action handlers can create
    // one on the fly via POST /api/listings.
    const dbListingsBySneaker = new Map();
    const catalogBySneakerName = new Map();
    const callerEmail = () => (localStorage.getItem('userEmail') || '').toLowerCase();

    async function refreshDbListings() {
        dbListingsBySneaker.clear();
        const email = callerEmail();
        if (!email) return;
        try {
            const resp = await fetch('/api/listings/mine', {
                headers: { 'X-User-Email': email },
                cache: 'no-store',
            });
            if (!resp.ok) return;
            const data = await resp.json();
            for (const l of (data.listings || [])) {
                const key = (l.sneaker_name || '').toLowerCase();
                if (!dbListingsBySneaker.has(key)) {
                    dbListingsBySneaker.set(key, { sizeMap: new Map(), all: [] });
                }
                const entry = dbListingsBySneaker.get(key);
                entry.all.push(l);
                entry.sizeMap.set(String(l.shoe_size), l);
            }
        } catch (_) { /* non-fatal — buttons fall back to localStorage-only */ }
    }

    async function refreshCatalog() {
        catalogBySneakerName.clear();
        try {
            const resp = await fetch('/api/sneakers/all', { cache: 'no-store' });
            if (!resp.ok) return;
            const data = await resp.json();
            for (const group of (data.groups || [])) {
                for (const item of (group.sneakers || [])) {
                    catalogBySneakerName.set(
                        String(item.sneaker_name || '').toLowerCase(),
                        item,
                    );
                }
            }
        } catch (_) { /* non-fatal — auto-create needs this; will fail-soft */ }
    }

    function lookupCatalog(sneakerName) {
        return catalogBySneakerName.get(String(sneakerName || '').toLowerCase()) || null;
    }

    function indexNewListing(listing) {
        const key = (listing.sneaker_name || '').toLowerCase();
        if (!dbListingsBySneaker.has(key)) {
            dbListingsBySneaker.set(key, { sizeMap: new Map(), all: [] });
        }
        const entry = dbListingsBySneaker.get(key);
        entry.all.push(listing);
        entry.sizeMap.set(String(listing.shoe_size), listing);
    }

    async function createListing({ sneakerId, size, condition, price, quantity }) {
        const form = new FormData();
        form.append('sneaker_id',    String(sneakerId));
        form.append('shoe_size',     String(size));
        form.append('condition',     condition || 'New');
        form.append('listing_price', String(price));
        form.append('quantity',      String(quantity));
        form.append('retail_price',  '0');
        const resp = await fetch('/api/listings', {
            method: 'POST',
            headers: { 'X-User-Email': callerEmail() },
            body: form,
        });
        if (!resp.ok) return null;
        const created = await resp.json().catch(() => null);
        if (!created?.ok || !created.listing_id) return null;
        // Pull the full record back so the index has the same shape as
        // /api/listings/mine.
        try {
            const r2 = await fetch(`/api/listings/${created.listing_id}`);
            if (r2.ok) {
                const j = await r2.json();
                if (j.listing) {
                    indexNewListing(j.listing);
                    return j.listing;
                }
            }
        } catch (_) { /* fall through */ }
        return null;
    }

    function lookupDbListing(sneakerName, size) {
        const entry = dbListingsBySneaker.get(String(sneakerName || '').toLowerCase());
        if (!entry) return null;
        if (size != null && entry.sizeMap.has(String(size))) {
            return entry.sizeMap.get(String(size));
        }
        // Size mismatch — fall back to the seller's first listing for this
        // sneaker so Update Price still has a row to push to.
        return entry.all[0] || null;
    }

    async function putListing(listingId, body) {
        const resp = await fetch(`/api/listings/${listingId}`, {
            method: 'PUT',
            headers: {
                'Content-Type': 'application/json',
                'X-User-Email': callerEmail(),
            },
            body: JSON.stringify(body),
        });
        return resp;
    }

    async function pushQuantityForSneaker(sneakerName, size, newQty, fallbackPrice) {
        const listing = lookupDbListing(sneakerName, size);
        if (listing) {
            const resp = await putListing(listing.listing_id, { quantity: newQty });
            if (resp.status === 403) return { ok: false, reason: 'forbidden' };
            if (!resp.ok) return { ok: false, reason: 'http-' + resp.status };
            const data = await resp.json().catch(() => null);
            if (data?.listing) listing.quantity = data.listing.quantity;
            return { ok: true, created: false };
        }
        // No matching DB listing — auto-create one for this seller using
        // the catalog's sneaker_id so the public detail page picks it up.
        const catalogItem = lookupCatalog(sneakerName);
        if (!catalogItem) return { ok: false, reason: 'no-catalog-entry' };
        const created = await createListing({
            sneakerId: catalogItem.sneaker_id,
            size,
            condition: 'New',
            price: fallbackPrice > 0 ? fallbackPrice : 1,
            quantity: newQty,
        });
        if (!created) return { ok: false, reason: 'create-failed' };
        return { ok: true, created: true };
    }

    async function pushPriceForSneaker(sneakerName, newPrice, fallbackSize, fallbackQty) {
        const entry = dbListingsBySneaker.get(String(sneakerName || '').toLowerCase());
        if (entry && entry.all.length) {
            // Update every listing the seller has for this sneaker — keeps
            // the price consistent across sizes the way the inventory row
            // implies.
            let okCount = 0;
            for (const l of entry.all) {
                const resp = await putListing(l.listing_id, { listing_price: newPrice });
                if (resp.ok) {
                    okCount += 1;
                    const data = await resp.json().catch(() => null);
                    if (data?.listing) l.listing_price = data.listing.listing_price;
                } else if (resp.status === 403) {
                    return { ok: false, reason: 'forbidden' };
                }
            }
            return { ok: okCount > 0, count: okCount, created: false };
        }
        // No DB listing — create one at the new price using the inventory
        // row's selected size / current local stock as a starting point.
        const catalogItem = lookupCatalog(sneakerName);
        if (!catalogItem) return { ok: false, reason: 'no-catalog-entry' };
        const created = await createListing({
            sneakerId: catalogItem.sneaker_id,
            size: fallbackSize,
            condition: 'New',
            price: newPrice,
            quantity: fallbackQty != null ? fallbackQty : 1,
        });
        if (!created) return { ok: false, reason: 'create-failed' };
        return { ok: true, created: true };
    }

    function getRows() {
        return Array.from(tableBody.querySelectorAll('tr'));
    }

    function rowIdFromDom(row) {
        const name = row.querySelector('.inv-name')?.textContent.trim() || '';
        return name.toLowerCase().replace(/[^a-z0-9.-]+/g, '_');
    }

    function parsePrice(value) {
        const numeric = String(value || '').replace(/[^0-9.]/g, '');
        const parsed = Number.parseFloat(numeric);
        return Number.isFinite(parsed) ? parsed : 0;
    }

    function parseStock(value) {
        const numeric = String(value || '').replace(/[^0-9-]/g, '');
        const parsed = Number.parseInt(numeric, 10);
        return Number.isFinite(parsed) ? parsed : 0;
    }

    function normalizeSize(size) {
        const parsed = Number.parseFloat(String(size || '').trim());
        if (!Number.isFinite(parsed)) return '9';
        if (Math.abs(parsed - Math.round(parsed)) < 0.001) return String(Math.round(parsed));
        return parsed.toFixed(1);
    }

    function sizeNumber(size) {
        const parsed = Number.parseFloat(String(size || '').trim());
        return Number.isFinite(parsed) ? parsed : 9;
    }

    function allSizeLabels() {
        const labels = [];
        for (let size = 6; size <= 12.5; size += 0.5) {
            labels.push(normalizeSize(size));
        }
        return labels;
    }

    function buildDefaultSizeStock(defaultSize, defaultStock) {
        const centerLabel = normalizeSize(sizeNumber(defaultSize));
        const sizes = allSizeLabels();
        const map = {};

        sizes.forEach(size => {
            if (size === centerLabel) {
                map[size] = Math.max(0, defaultStock);
            } else {
                map[size] = 0;
            }
        });

        if (!Object.prototype.hasOwnProperty.call(map, centerLabel)) {
            map[centerLabel] = Math.max(0, defaultStock);
        }

        return map;
    }

    function getSelectedSizeFromRow(row) {
        const sizeSelect = row.querySelector('.inv-size-select');
        if (sizeSelect) return normalizeSize(sizeSelect.value);

        return normalizeSize(row.children[1]?.textContent.trim() || '9');
    }

    function sizeStockTotal(item) {
        return Object.values(item.sizeStock || {}).reduce((sum, value) => {
            const stock = Number.isFinite(value) ? value : 0;
            return sum + Math.max(0, stock);
        }, 0);
    }

    function randomStockLevel(minValue, maxValue) {
        const min = Number.isFinite(minValue) ? Math.floor(minValue) : 8;
        const max = Number.isFinite(maxValue) ? Math.floor(maxValue) : 36;
        const safeMin = Math.max(2, Math.min(min, max));
        const safeMax = Math.max(safeMin, max);
        return Math.floor(Math.random() * (safeMax - safeMin + 1)) + safeMin;
    }

    function fillZeroSizeStock(sizeStock, minStockPerSize, maxStockPerSize) {
        const filled = {};

        Object.keys(sizeStock || {}).forEach(size => {
            const current = Number.parseInt(sizeStock[size], 10);
            filled[size] = Number.isFinite(current) && current > 1
                ? current
                : randomStockLevel(minStockPerSize, maxStockPerSize);
        });

        return filled;
    }

    function readInventoryFromDom() {
        return getRows().map(row => {
            const statusText = row.querySelector('.status-badge')?.textContent.trim().toLowerCase() || 'active';
            const defaultSize = getSelectedSizeFromRow(row);
            const defaultStock = parseStock(row.children[2]?.textContent);
            return {
                id: rowIdFromDom(row),
                // Canonical sneaker_name as it appears in listings.sneaker_name —
                // used to look up the matching DB row when the seller hits
                // Increase Stock or Update Price.
                sneakerName: row.querySelector('.inv-name')?.textContent.trim() || '',
                selectedSize: defaultSize,
                sizeStock: buildDefaultSizeStock(defaultSize, defaultStock),
                status: statusText,
                price: parsePrice(row.querySelector('.inv-price')?.textContent)
            };
        });
    }

    function getStoredInventory() {
        try {
            const raw = localStorage.getItem(storageKey);
            const parsed = raw ? JSON.parse(raw) : null;
            return Array.isArray(parsed) ? parsed : null;
        } catch (error) {
            return null;
        }
    }

    function saveInventory(items) {
        localStorage.setItem(storageKey, JSON.stringify(items));
    }

    function normalizeInventory(storedItems, fallbackItems) {
        if (!storedItems) {
            return fallbackItems.map(item => ({
                ...item,
                sizeStock: fillZeroSizeStock(item.sizeStock, 8, 36)
            }));
        }

        const storedMap = new Map(storedItems.map(item => [item.id, item]));
        return fallbackItems.map(item => {
            const saved = storedMap.get(item.id);
            if (!saved) return item;

            const fallbackSizeStock = item.sizeStock || buildDefaultSizeStock(item.selectedSize, 0);
            const savedSizeStock = (saved.sizeStock && typeof saved.sizeStock === 'object') ? saved.sizeStock : null;

            const mergedSizeStock = {};
            Object.keys(fallbackSizeStock).forEach(size => {
                const savedValue = savedSizeStock ? Number.parseInt(savedSizeStock[size], 10) : NaN;
                mergedSizeStock[size] = Number.isFinite(savedValue) ? Math.max(0, savedValue) : fallbackSizeStock[size];
            });

            if (savedSizeStock) {
                Object.keys(savedSizeStock).forEach(size => {
                    if (Object.prototype.hasOwnProperty.call(mergedSizeStock, size)) return;
                    const parsed = Number.parseInt(savedSizeStock[size], 10);
                    mergedSizeStock[normalizeSize(size)] = Number.isFinite(parsed) ? Math.max(0, parsed) : 0;
                });
            }

            const selectedSize = normalizeSize(saved.selectedSize || item.selectedSize);
            if (!Object.prototype.hasOwnProperty.call(mergedSizeStock, selectedSize)) {
                mergedSizeStock[selectedSize] = 0;
            }

            return {
                ...item,
                selectedSize,
                sizeStock: fillZeroSizeStock(mergedSizeStock, 8, 36),
                status: typeof saved.status === 'string' ? saved.status : item.status,
                price: Number.isFinite(saved.price) ? saved.price : item.price
            };
        });
    }

    function formatPrice(price) {
        const rounded = Math.round(price * 100) / 100;
        if (Number.isInteger(rounded)) return '£' + rounded;
        return '£' + rounded.toFixed(2);
    }

    function displayStockCell(cell, stock) {
        if (stock <= 0) {
            cell.innerHTML = '<span class="stock-zero">0</span> <i class="bi bi-exclamation-circle stock-warn"></i>';
            return;
        }

        cell.textContent = String(stock);
    }

    function renderSizeSelect(row, item) {
        const sizeCell = row.children[1];
        if (!sizeCell) return;

        const sizes = Object.keys(item.sizeStock || {}).sort((a, b) => sizeNumber(a) - sizeNumber(b));
        if (sizes.length === 0) {
            const fallback = normalizeSize(item.selectedSize || '9');
            item.sizeStock = { [fallback]: 0 };
            item.selectedSize = fallback;
        }

        const finalSizes = Object.keys(item.sizeStock).sort((a, b) => sizeNumber(a) - sizeNumber(b));
        if (!Object.prototype.hasOwnProperty.call(item.sizeStock, item.selectedSize)) {
            item.selectedSize = finalSizes[0];
        }

        let select = sizeCell.querySelector('.inv-size-select');
        if (!select) {
            select = document.createElement('select');
            select.className = 'inv-size-select';
            sizeCell.innerHTML = '';
            sizeCell.appendChild(select);

            select.addEventListener('change', () => {
                item.selectedSize = normalizeSize(select.value);
                saveInventory(inventoryItems);
                render(inventoryItems);
            });
        }

        select.innerHTML = finalSizes
            .map(size => '<option value="' + size + '">' + size + '</option>')
            .join('');
        select.value = item.selectedSize;
    }

    function statusClass(status) {
        const normalized = String(status || '').toLowerCase();
        if (normalized === 'sold') return 'sold';
        if (normalized === 'paused') return 'paused';
        return 'active';
    }

    function statusLabel(status) {
        const normalized = statusClass(status);
        if (normalized === 'sold') return 'Sold';
        if (normalized === 'paused') return 'Paused';
        return 'Active';
    }

    function updateStats(items) {
        const statNumbers = document.querySelectorAll('.inv-stat-card .inv-stat-number');
        if (statNumbers.length < 3) return;

        const totalListings = items.length;
        const unitsAvailable = items.reduce((sum, item) => sum + sizeStockTotal(item), 0);
        const unitsSold = Math.max(120, Math.round(unitsAvailable * 0.35));

        statNumbers[0].textContent = String(totalListings);
        statNumbers[1].textContent = String(unitsAvailable);
        statNumbers[2].textContent = String(unitsSold);
    }

    function updateLowStockAlert(items) {
        const alertBox = document.querySelector('.low-stock-alert');
        const alertText = alertBox?.querySelector('p');
        if (!alertBox || !alertText) return;

        const zeroCount = items.filter(item => sizeStockTotal(item) <= 0).length;
        if (zeroCount > 0) {
            alertBox.classList.remove('all-good');
            alertText.textContent = 'You have ' + zeroCount + ' listings with 0 stock. Consider restocking or pausing these listings.';
            return;
        }

        alertBox.classList.add('all-good');
        alertText.textContent = 'All listings currently have stock available.';
    }

    function render(items) {
        const rows = getRows();
        const itemMap = new Map(items.map(item => [item.id, item]));

        rows.forEach(row => {
            const item = itemMap.get(rowIdFromDom(row));
            if (!item) return;

            renderSizeSelect(row, item);

            const stockCell = row.children[2];
            const statusBadge = row.querySelector('.status-badge');
            const priceCell = row.querySelector('.inv-price');
            const selectedStock = Math.max(0, item.sizeStock[item.selectedSize] || 0);

            displayStockCell(stockCell, selectedStock);

            const normalizedStatus = sizeStockTotal(item) <= 0 ? 'paused' : statusClass(item.status);
            item.status = normalizedStatus;

            if (statusBadge) {
                statusBadge.className = 'status-badge ' + normalizedStatus;
                statusBadge.textContent = statusLabel(normalizedStatus);
            }

            if (priceCell) {
                priceCell.textContent = formatPrice(item.price);
            }
        });

        updateStats(items);
        updateLowStockAlert(items);
    }

    function attachActions(items) {
        const itemMap = new Map(items.map(item => [item.id, item]));

        getRows().forEach(row => {
            const rowId = rowIdFromDom(row);
            const buttons = row.querySelectorAll('.inv-btn');
            const increaseButton = buttons[0];
            const updatePriceButton = buttons[1];

            // Inject a "Decrease Stock" button next to the existing two so
            // the seller can subtract from a size without editing the row
            // by hand. Only added once even if attachActions runs again.
            const actionsCell = row.querySelector('.inv-actions');
            let decreaseButton = row.querySelector('.inv-btn[data-action="decrease"]');
            if (actionsCell && !decreaseButton) {
                decreaseButton = document.createElement('button');
                decreaseButton.className = 'inv-btn';
                decreaseButton.dataset.action = 'decrease';
                decreaseButton.textContent = 'Decrease Stock';
                actionsCell.insertBefore(decreaseButton, updatePriceButton || null);
            }

            if (decreaseButton) {
                decreaseButton.addEventListener('click', async () => {
                    const item = itemMap.get(rowId);
                    if (!item) return;

                    const size = getSelectedSizeFromRow(row);
                    item.selectedSize = size;
                    const currentStock = Math.max(0, item.sizeStock[size] || 0);
                    if (currentStock <= 0) {
                        alert('There is no stock to decrease for size ' + size + '.');
                        return;
                    }

                    const amountInput = prompt(
                        'How many units do you want to remove from size ' + size + '? (max ' + currentStock + ')',
                        '1',
                    );
                    if (amountInput === null) return;
                    const amount = Number.parseInt(amountInput.trim(), 10);
                    if (!Number.isFinite(amount) || amount <= 0) {
                        alert('Please enter a valid whole number greater than 0.');
                        return;
                    }
                    const removed = Math.min(amount, currentStock);
                    const newStock = currentStock - removed;
                    item.sizeStock[size] = newStock;

                    saveInventory(items);
                    render(items);

                    // Push the lowered quantity to the matching DB listing —
                    // the public detail page's "X items in stock" line will
                    // tick down accordingly. If the seller doesn't yet own
                    // a DB row for this (sneaker, size), there's nothing to
                    // sync, which is the right behavior for "decrease".
                    const sneakerName = item.sneakerName || item.id;
                    const listing = lookupDbListing(sneakerName, size);
                    if (!listing) return;
                    const resp = await putListing(listing.listing_id, { quantity: newStock });
                    if (resp.status === 403) {
                        alert("You don't own this listing — DB not updated.");
                        return;
                    }
                    if (resp.ok) {
                        const data = await resp.json().catch(() => null);
                        if (data?.listing) listing.quantity = data.listing.quantity;
                    }
                });
            }

            if (increaseButton) {
                increaseButton.addEventListener('click', async () => {
                    const item = itemMap.get(rowId);
                    if (!item) return;

                    const amountInput = prompt('How many units do you want to add?', '1');
                    if (amountInput === null) return;

                    const amount = Number.parseInt(amountInput.trim(), 10);
                    if (!Number.isFinite(amount) || amount <= 0) {
                        alert('Please enter a valid whole number greater than 0.');
                        return;
                    }

                    const size = getSelectedSizeFromRow(row);
                    item.selectedSize = size;
                    const currentStock = Math.max(0, item.sizeStock[size] || 0);
                    const newStock = currentStock + amount;
                    item.sizeStock[size] = newStock;

                    if (sizeStockTotal(item) > 0 && (item.status === 'paused' || item.status === 'sold')) {
                        item.status = 'active';
                    }

                    saveInventory(items);
                    render(items);

                    // Push the new quantity to the matching DB listing so
                    // the public detail page reflects it. If the seller
                    // doesn't yet own a DB row for this (sneaker, size),
                    // create one on the fly using the row's current price.
                    const sneakerName = item.sneakerName || item.id;
                    const result = await pushQuantityForSneaker(sneakerName, size, newStock, item.price);
                    if (!result.ok) {
                        if (result.reason === 'no-catalog-entry') {
                            alert("This sneaker isn't in the catalog, so a DB listing couldn't be created.");
                        } else if (result.reason === 'forbidden') {
                            alert("You don't own a listing for this sneaker — DB not updated.");
                        } else if (result.reason === 'create-failed') {
                            alert("Couldn't create a DB listing for this sneaker.");
                        }
                    }
                });
            }

            if (updatePriceButton) {
                updatePriceButton.addEventListener('click', async () => {
                    const item = itemMap.get(rowId);
                    if (!item) return;

                    const priceInput = prompt('Enter the new listing price (GBP):', String(item.price));
                    if (priceInput === null) return;

                    const newPrice = parsePrice(priceInput);
                    if (!Number.isFinite(newPrice) || newPrice <= 0) {
                        alert('Please enter a valid price greater than 0.');
                        return;
                    }

                    item.price = Math.round(newPrice * 100) / 100;

                    saveInventory(items);
                    render(items);

                    const sneakerName = item.sneakerName || item.id;
                    const fallbackSize = item.selectedSize || getSelectedSizeFromRow(row);
                    const fallbackQty = sizeStockTotal(item) > 0 ? sizeStockTotal(item) : 1;
                    const result = await pushPriceForSneaker(sneakerName, item.price, fallbackSize, fallbackQty);
                    if (!result.ok) {
                        if (result.reason === 'no-catalog-entry') {
                            alert("This sneaker isn't in the catalog, so a DB listing couldn't be created.");
                        } else if (result.reason === 'forbidden') {
                            alert("You don't own a listing for this sneaker — DB not updated.");
                        } else if (result.reason === 'create-failed') {
                            alert("Couldn't create a DB listing for this sneaker.");
                        }
                    }
                });
            }
        });
    }

    const domInventory = readInventoryFromDom();
    const storedInventory = getStoredInventory();
    const inventoryItems = normalizeInventory(storedInventory, domInventory);

    saveInventory(inventoryItems);
    attachActions(inventoryItems);
    render(inventoryItems);

    // Kick off the DB listings index + catalog lookup in the background
    // so the action buttons have a hot lookup table by the time the
    // seller clicks anything. Failure is non-fatal — buttons fall back
    // to local-only.
    Promise.all([refreshDbListings(), refreshCatalog()]);
});