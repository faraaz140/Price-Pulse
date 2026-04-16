document.addEventListener('DOMContentLoaded', () => {
    function getBasketCount() {
        try {
            const raw = localStorage.getItem('basketItems');
            const parsed = raw ? JSON.parse(raw) : [];
            if (!Array.isArray(parsed)) return 0;
            return parsed.reduce((sum, item) => sum + Number(item.quantity || 1), 0);
        } catch (error) {
            return 0;
        }
    }

    function renderTopbarBasketCount() {
        const countEl = document.getElementById('topbar-basket-count');
        if (!countEl) return;
        countEl.textContent = String(getBasketCount());
    }

    function formatCurrency(value) {
        const amount = Number(value || 0);
        return '£' + amount.toLocaleString('en-GB');
    }

    function readConfirmation() {
        try {
            const raw = localStorage.getItem('lastOrderConfirmation');
            const parsed = raw ? JSON.parse(raw) : null;
            return parsed && typeof parsed === 'object' ? parsed : null;
        } catch (error) {
            return null;
        }
    }

    const data = readConfirmation();

    if (!data) {
        window.location.href = 'index.html';
        return;
    }

    const shipping = data.shippingAddress || {};

    const idEl = document.getElementById('confirm-order-id');
    const productEl = document.getElementById('confirm-product');
    const sizeEl = document.getElementById('confirm-size');
    const totalEl = document.getElementById('confirm-total');
    const emailEl = document.getElementById('confirm-email');
    const fullNameEl = document.getElementById('confirm-full-name');
    const address1El = document.getElementById('confirm-address-1');
    const address2El = document.getElementById('confirm-address-2');
    const cityEl = document.getElementById('confirm-city');
    const townEl = document.getElementById('confirm-town');
    const postcodeEl = document.getElementById('confirm-postcode');
    const countryEl = document.getElementById('confirm-country');

    if (idEl) idEl.textContent = String(data.orderId || '-');
    if (productEl) {
        const productText = [data.productName, data.colorway].filter(Boolean).join(' - ');
        productEl.textContent = productText || '-';
    }
    if (sizeEl) sizeEl.textContent = data.size || '-';
    if (totalEl) totalEl.textContent = formatCurrency(data.total || 0);
    if (emailEl) emailEl.textContent = shipping.email || 'your email address';

    if (fullNameEl) fullNameEl.textContent = shipping.fullName || '-';
    if (address1El) address1El.textContent = shipping.address1 || '-';
    if (address2El) {
        address2El.textContent = shipping.address2 || '';
    }
    if (cityEl) cityEl.textContent = shipping.city || '-';
    if (townEl) townEl.textContent = shipping.town || '-';
    if (postcodeEl) postcodeEl.textContent = shipping.postcode || '-';
    if (countryEl) countryEl.textContent = shipping.country || '-';

    document.getElementById('track-order-btn')?.addEventListener('click', () => {
        alert('Tracking updates will be sent to ' + (shipping.email || 'your email') + '.');
    });

    renderTopbarBasketCount();

    window.addEventListener('storage', event => {
        if (event.key === 'basketItems') {
            renderTopbarBasketCount();
        }
    });
});