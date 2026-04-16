document.addEventListener('DOMContentLoaded', () => {
    const listEl = document.getElementById('basket-list');
    const emptyEl = document.getElementById('basket-empty');
    const previewEl = document.getElementById('preview-card');
    const itemsCountEl = document.getElementById('summary-items');
    const subtotalEl = document.getElementById('summary-subtotal');
    const totalEl = document.getElementById('summary-total');
    const previewCheckoutBtn = document.getElementById('preview-checkout-btn');

    function formatCurrency(value) {
        return '£' + Number(value || 0).toLocaleString('en-GB');
    }

    function readBasket() {
        try {
            const raw = localStorage.getItem('basketItems');
            const parsed = raw ? JSON.parse(raw) : [];
            return Array.isArray(parsed) ? parsed : [];
        } catch (error) {
            return [];
        }
    }

    function saveBasket(items) {
        localStorage.setItem('basketItems', JSON.stringify(items));
    }

    function getBasketCount(items) {
        return items.reduce((sum, item) => sum + Number(item.quantity || 1), 0);
    }

    function renderTopbarBasketCount() {
        const countEl = document.getElementById('topbar-basket-count');
        if (!countEl) return;
        countEl.textContent = String(getBasketCount(basketItems));
    }

    let basketItems = readBasket();
    let previewId = basketItems[0]?.id || null;

    function getPreviewItem() {
        return basketItems.find(item => item.id === previewId) || basketItems[0] || null;
    }

    function renderPreview() {
        const item = getPreviewItem();

        if (!item) {
            previewEl.className = 'preview-card empty';
            previewEl.textContent = 'Add items to basket to preview them here.';
            return;
        }

        previewEl.className = 'preview-card';
        previewEl.innerHTML = `
            <div class="preview-top">
                <img src="${item.image || 'jordan1.jpg'}" alt="${item.productName || 'Sneaker'}">
                <div>
                    <strong>${item.productName || 'Sneaker Listing'}</strong>
                    <p>${item.colorway || ''}</p>
                    <p>Size: ${item.size || 'Not selected'} • Qty: ${Number(item.quantity || 1)}</p>
                    <p>${formatCurrency(Number(item.price || 0) * Number(item.quantity || 1))}</p>
                </div>
            </div>
        `;
    }

    function renderTotals() {
        const totalItems = getBasketCount(basketItems);
        const subtotal = basketItems.reduce((sum, item) => {
            return sum + Number(item.price || 0) * Number(item.quantity || 1);
        }, 0);

        itemsCountEl.textContent = String(totalItems);
        subtotalEl.textContent = formatCurrency(subtotal);
        totalEl.textContent = formatCurrency(subtotal);

        previewCheckoutBtn.disabled = basketItems.length === 0;
    }

    function changeQuantity(itemId, delta) {
        basketItems = basketItems.map(item => {
            if (item.id !== itemId) return item;
            const next = Math.max(1, Number(item.quantity || 1) + delta);
            return { ...item, quantity: next };
        });
        saveBasket(basketItems);
        render();
    }

    function removeItem(itemId) {
        basketItems = basketItems.filter(item => item.id !== itemId);
        if (previewId === itemId) {
            previewId = basketItems[0]?.id || null;
        }
        saveBasket(basketItems);
        render();
    }

    function renderList() {
        listEl.innerHTML = '';
        const isEmpty = basketItems.length === 0;
        emptyEl.hidden = !isEmpty;

        if (isEmpty) return;

        basketItems.forEach(item => {
            const article = document.createElement('article');
            article.className = 'basket-item' + (item.id === getPreviewItem()?.id ? ' active' : '');
            article.innerHTML = `
                <img src="${item.image || 'jordan1.jpg'}" alt="${item.productName || 'Sneaker'}">
                <div>
                    <h3>${item.productName || 'Sneaker Listing'}</h3>
                    <div class="basket-meta">${item.colorway || ''}</div>
                    <div class="basket-meta">Size: ${item.size || 'Not selected'} • ${item.condition || 'New'}</div>
                    <div class="basket-price">${formatCurrency(item.price || 0)} each</div>
                </div>
                <div class="basket-controls">
                    <div class="qty-controls">
                        <button type="button" class="qty-minus">-</button>
                        <span>${Number(item.quantity || 1)}</span>
                        <button type="button" class="qty-plus">+</button>
                    </div>
                    <button type="button" class="preview-btn">Preview</button>
                    <button type="button" class="remove-btn">Remove</button>
                </div>
            `;

            article.querySelector('.qty-minus')?.addEventListener('click', () => changeQuantity(item.id, -1));
            article.querySelector('.qty-plus')?.addEventListener('click', () => changeQuantity(item.id, 1));
            article.querySelector('.remove-btn')?.addEventListener('click', () => removeItem(item.id));
            article.querySelector('.preview-btn')?.addEventListener('click', () => {
                previewId = item.id;
                render();
            });

            listEl.appendChild(article);
        });
    }

    function goToCheckoutPreview() {
        const item = getPreviewItem();
        if (!item) return;

        const quantity = Number(item.quantity || 1);
        localStorage.setItem('checkoutOrderDraft', JSON.stringify({
            ...item,
            price: Number(item.price || 0) * quantity,
            quantity,
            inventorySize: item.inventorySize || item.size,
            size: quantity > 1 ? `${item.size} x${quantity}` : item.size
        }));

        window.location.href = 'checkout.html';
    }

    function render() {
        renderList();
        renderPreview();
        renderTotals();
        renderTopbarBasketCount();
    }

    previewCheckoutBtn.addEventListener('click', goToCheckoutPreview);
    render();
});