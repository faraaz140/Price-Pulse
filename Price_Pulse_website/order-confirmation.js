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

    // ── Leave a Review ──
    // The seller name was carried through from checkout via the
    // lastOrderConfirmation payload (data.sellerName). We use it as the
    // path segment when POSTing to /api/sellers/<name>/reviews so the
    // backend can update the right seller's rating + tier.
    const reviewBlock     = document.getElementById('review-block');
    const reviewForm      = document.getElementById('review-form');
    const reviewSellerEl  = document.getElementById('review-seller-name');
    const reviewStatus    = document.getElementById('review-status');
    const reviewSubmit    = document.getElementById('review-submit');
    const reviewPicker    = document.getElementById('review-seller-picker');
    const reviewSelect    = document.getElementById('review-seller-select');

    // The seller name picked at checkout. May be empty when the buyer
    // came from a flow that didn't capture one — in that case we let
    // them choose from the full list of sellers via the dropdown.
    let activeSellerName = (data.sellerName || '').trim();
    const updateHeading = () => {
        if (reviewSellerEl) reviewSellerEl.textContent = activeSellerName || 'a seller';
    };
    updateHeading();

    if (!activeSellerName && reviewPicker && reviewSelect) {
        reviewPicker.style.display = 'block';
        fetch('/api/sellers')
            .then(r => r.ok ? r.json() : null)
            .then(data => {
                const sellers = data?.sellers || [];
                if (!sellers.length) {
                    reviewSelect.innerHTML = '<option value="" disabled selected>No sellers available</option>';
                    return;
                }
                reviewSelect.innerHTML = '<option value="" disabled selected>Select a seller…</option>';
                sellers.forEach(s => {
                    const opt = document.createElement('option');
                    opt.value = s.display_name;
                    opt.textContent = `${s.display_name} (★${s.rating}, ${s.tier})`;
                    reviewSelect.appendChild(opt);
                });
            })
            .catch(() => {
                reviewSelect.innerHTML = '<option value="" disabled selected>Could not load sellers</option>';
            });
        reviewSelect.addEventListener('change', () => {
            activeSellerName = reviewSelect.value;
            updateHeading();
        });
    }

    // Don't let a single buyer submit twice for the same order.
    const reviewedKey = 'reviewedOrders';
    const reviewedOrders = (() => {
        try {
            const parsed = JSON.parse(localStorage.getItem(reviewedKey) || '[]');
            return Array.isArray(parsed) ? parsed : [];
        } catch (_) { return []; }
    })();
    if (reviewBlock && data.orderId && reviewedOrders.includes(data.orderId)) {
        reviewBlock.classList.add('is-done');
    }

    reviewForm?.addEventListener('submit', async (e) => {
        e.preventDefault();
        if (!activeSellerName) {
            reviewStatus.textContent = 'Pick a seller from the dropdown above first.';
            reviewStatus.className = 'review-status error';
            return;
        }
        const checked = reviewForm.querySelector('input[name="rating"]:checked');
        if (!checked) {
            reviewStatus.textContent = 'Please pick a star rating first.';
            reviewStatus.className = 'review-status error';
            return;
        }
        const rating = Number(checked.value);
        const comment = document.getElementById('review-comment')?.value || '';

        reviewSubmit.disabled = true;
        reviewStatus.textContent = 'Submitting…';
        reviewStatus.className = 'review-status';
        try {
            const resp = await fetch(
                '/api/sellers/' + encodeURIComponent(activeSellerName) + '/reviews',
                {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        rating,
                        comment,
                        buyer_email: shipping.email || '',
                        order_id: data.orderId,
                    }),
                },
            );
            const body = await resp.json().catch(() => null);
            if (!resp.ok || !(body && body.ok)) {
                reviewStatus.textContent = (body && body.error) || 'Could not submit review.';
                reviewStatus.className = 'review-status error';
                return;
            }
            reviewStatus.textContent =
                'Review submitted — ' + activeSellerName + ' is now ' +
                body.tier.toUpperCase() + ' (avg ' + body.rating.toFixed(2) + ' over ' +
                body.review_count + ' review' + (body.review_count === 1 ? '' : 's') + ').';
            reviewStatus.className = 'review-status success';
            reviewBlock.classList.add('is-done');

            // Persist so a refresh doesn't show the form again.
            if (data.orderId && !reviewedOrders.includes(data.orderId)) {
                reviewedOrders.push(data.orderId);
                try { localStorage.setItem(reviewedKey, JSON.stringify(reviewedOrders)); } catch (_) {}
            }
        } catch (_) {
            reviewStatus.textContent = 'Network error — try again.';
            reviewStatus.className = 'review-status error';
        } finally {
            reviewSubmit.disabled = false;
        }
    });

    renderTopbarBasketCount();

    window.addEventListener('storage', event => {
        if (event.key === 'basketItems') {
            renderTopbarBasketCount();
        }
    });
});