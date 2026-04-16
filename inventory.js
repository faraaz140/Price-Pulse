document.addEventListener('DOMContentLoaded', () => {
    const tableBody = document.querySelector('.inv-table tbody');
    if (!tableBody) return;

    const sellerName = (localStorage.getItem('userName') || 'SneakerVault').trim().toLowerCase();
    const storageKey = 'sellerInventoryData:' + sellerName;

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
            const increaseButton = row.querySelectorAll('.inv-btn')[0];
            const updatePriceButton = row.querySelectorAll('.inv-btn')[1];

            if (increaseButton) {
                increaseButton.addEventListener('click', () => {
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
                    item.sizeStock[size] = currentStock + amount;

                    if (sizeStockTotal(item) > 0 && (item.status === 'paused' || item.status === 'sold')) {
                        item.status = 'active';
                    }

                    saveInventory(items);
                    render(items);
                });
            }

            if (updatePriceButton) {
                updatePriceButton.addEventListener('click', () => {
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
});