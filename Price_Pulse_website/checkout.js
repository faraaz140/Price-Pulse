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
        const number = Number(value || 0);
        return '£' + number.toLocaleString('en-GB');
    }

    function getDraftOrder() {
        try {
            const raw = localStorage.getItem('checkoutOrderDraft');
            const parsed = raw ? JSON.parse(raw) : null;
            return parsed && typeof parsed === 'object' ? parsed : null;
        } catch (error) {
            return null;
        }
    }

    function getSelectedShipping() {
        const selected = document.querySelector('input[name="shipping"]:checked');
        const parsed = Number.parseFloat(selected?.value || '5');
        return Number.isFinite(parsed) ? parsed : 5;
    }

    function getSellerInventoryStorage() {
        try {
            const raw = localStorage.getItem('sellerInventoryState');
            const parsed = raw ? JSON.parse(raw) : {};
            return parsed && typeof parsed === 'object' ? parsed : {};
        } catch (error) {
            return {};
        }
    }

    function saveSellerInventoryStorage(data) {
        localStorage.setItem('sellerInventoryState', JSON.stringify(data));
    }

    function reduceSellerInventory(orderDraft) {
        const pageKey = String(orderDraft?.sourcePage || '').trim();
        const sellerName = String(orderDraft?.sellerName || '').trim();
        const boughtSize = String(orderDraft?.inventorySize || orderDraft?.size || '').replace(/\s*x\d+$/i, '').trim();
        const quantity = Math.max(Number.parseInt(orderDraft?.quantity || 1, 10) || 1, 1);

        if (!pageKey || !sellerName) return;

        const allPages = getSellerInventoryStorage();
        const pageState = allPages[pageKey];
        const sellerState = pageState?.[sellerName];
        if (!sellerState) return;

        const currentCount = Math.max(Number(sellerState.itemsCount || 0), 0);
        const nextSizes = Array.isArray(sellerState.sizes) ? [...sellerState.sizes] : [];
        const sizeIndex = nextSizes.findIndex(size => String(size).trim() === boughtSize);
        if (sizeIndex >= 0) {
            nextSizes.splice(sizeIndex, 1);
        }

        let nextCount = Math.max(currentCount - quantity, 0);
        if (!nextSizes.length) {
            nextCount = 0;
        } else if (nextCount < nextSizes.length) {
            nextCount = nextSizes.length;
        }

        sellerState.itemsCount = nextCount;
        sellerState.sizes = nextSizes;
        saveSellerInventoryStorage(allPages);
    }

    const draft = getDraftOrder() || {
        productName: 'Sneaker Listing',
        colorway: '',
        size: 'Not selected',
        sellerName: '',
        image: 'jordan1.jpg',
        price: 0,
        shipping: 5
    };

    const summaryImage = document.getElementById('summary-image');
    const summaryName = document.getElementById('summary-name');
    const summaryColorway = document.getElementById('summary-colorway');
    const summarySize = document.getElementById('summary-size');
    const summarySeller = document.getElementById('summary-seller');
    const summarySubtotal = document.getElementById('summary-subtotal');
    const summaryShipping = document.getElementById('summary-shipping');
    const summaryTotal = document.getElementById('summary-total');
    const completeBtn = document.getElementById('complete-purchase-btn');
    const termsCheckbox = document.getElementById('terms-checkbox');

    if (summaryImage) summaryImage.src = draft.image || 'jordan1.jpg';
    if (summaryName) summaryName.textContent = draft.productName || 'Sneaker Listing';
    if (summaryColorway) summaryColorway.textContent = draft.colorway || 'Selected colorway';
    if (summarySize) summarySize.textContent = draft.size || 'Not selected';
    if (summarySeller) summarySeller.textContent = draft.sellerName || 'Not selected';

    function renderTotals() {
        const subtotal = Number(draft.price || 0);
        const shipping = getSelectedShipping();
        const total = subtotal + shipping;

        if (summarySubtotal) summarySubtotal.textContent = formatCurrency(subtotal);
        if (summaryShipping) summaryShipping.textContent = formatCurrency(shipping);
        if (summaryTotal) summaryTotal.textContent = formatCurrency(total);
        if (completeBtn) completeBtn.textContent = 'Complete Purchase - ' + formatCurrency(total);
    }

    function loadBuyerDefaults() {
        const userName = localStorage.getItem('userName') || '';
        const role = localStorage.getItem('userRole') || '';

        const fullNameInput = document.getElementById('full-name');
        const emailInput = document.getElementById('email');
        const nameOnCardInput = document.getElementById('name-on-card');

        if (userName && fullNameInput && !fullNameInput.value) fullNameInput.value = userName;
        if (userName && nameOnCardInput && !nameOnCardInput.value) nameOnCardInput.value = userName;
        if (role === 'buyer' && emailInput && !emailInput.value) {
            emailInput.value = 'buyer@example.com';
        }
    }

    // Tracks which payment method is currently selected via the tabs
    // above the payment card. Card → use the existing card form +
    // Complete Purchase button. PayPal → render the Smart Button and
    // bypass the card-number / name-on-card / expiry / cvv requirement.
    let paymentMethod = 'card';

    function validateCheckout(method) {
        const which = method || paymentMethod;
        const requiredIds = [
            'full-name', 'email', 'address-1',
            'city', 'town', 'postcode', 'country',
        ];
        if (which === 'card') {
            requiredIds.push('card-number', 'name-on-card', 'expiry', 'cvv');
        }
        for (const id of requiredIds) {
            const input = document.getElementById(id);
            if (!input || !String(input.value || '').trim()) {
                input?.focus();
                return false;
            }
        }
        return termsCheckbox?.checked;
    }

    function saveOrder() {
        let orders = [];
        try {
            const raw = localStorage.getItem('buyerOrders');
            const parsed = raw ? JSON.parse(raw) : [];
            orders = Array.isArray(parsed) ? parsed : [];
        } catch (error) {
            orders = [];
        }

        const shipping = getSelectedShipping();
        const subtotal = Number(draft.price || 0);
        const orderRecord = {
            id: Date.now(),
            productName: draft.productName,
            colorway: draft.colorway,
            sellerName: draft.sellerName || '',
            size: draft.size,
            inventorySize: draft.inventorySize || draft.size,
            quantity: Number(draft.quantity || 1),
            sourcePage: draft.sourcePage || '',
            condition: draft.condition || 'New',
            image: draft.image,
            subtotal,
            shipping,
            total: subtotal + shipping,
            status: 'Processing',
            createdAt: new Date().toISOString(),
            shippingAddress: {
                fullName: (document.getElementById('full-name')?.value || '').trim(),
                email: (document.getElementById('email')?.value || '').trim(),
                address1: (document.getElementById('address-1')?.value || '').trim(),
                address2: (document.getElementById('address-2')?.value || '').trim(),
                city: (document.getElementById('city')?.value || '').trim(),
                town: (document.getElementById('town')?.value || '').trim(),
                postcode: (document.getElementById('postcode')?.value || '').trim(),
                country: (document.getElementById('country')?.value || '').trim()
            }
        };

        orders.unshift(orderRecord);

        localStorage.setItem('buyerOrders', JSON.stringify(orders));
        return orderRecord;
    }

    document.querySelectorAll('input[name="shipping"]').forEach(input => {
        input.addEventListener('change', renderTotals);
    });

    termsCheckbox?.addEventListener('change', () => {
        if (completeBtn) completeBtn.disabled = !termsCheckbox.checked;
    });

    completeBtn?.addEventListener('click', () => {
        if (!validateCheckout()) {
            alert('Please complete all required fields and accept the terms before purchasing.');
            return;
        }

        completePurchase();
    });

    function completePurchase(extra) {
        const savedOrder = saveOrder();
        reduceSellerInventory(savedOrder);

        localStorage.setItem('lastOrderConfirmation', JSON.stringify({
            orderId: savedOrder.id,
            productName: savedOrder.productName,
            colorway: savedOrder.colorway,
            sellerName: savedOrder.sellerName,
            size: savedOrder.size,
            total: savedOrder.total,
            createdAt: savedOrder.createdAt,
            shippingAddress: savedOrder.shippingAddress,
            ...(extra || {}),
        }));

        localStorage.removeItem('checkoutOrderDraft');
        window.location.href = 'order-confirmation.html';
    }

    // ── Payment-method tabs + PayPal Smart Buttons ──
    const cardPane   = document.getElementById('pay-pane-card');
    const paypalPane = document.getElementById('pay-pane-paypal');
    const tabCard    = document.getElementById('pay-tab-card');
    const tabPaypal  = document.getElementById('pay-tab-paypal');
    let paypalRendered = false;

    function setPaymentMethod(method) {
        paymentMethod = method;
        const isCard = method === 'card';
        cardPane?.classList.toggle('is-active', isCard);
        paypalPane?.classList.toggle('is-active', !isCard);
        tabCard?.classList.toggle('is-active', isCard);
        tabPaypal?.classList.toggle('is-active', !isCard);
        tabCard?.setAttribute('aria-selected', String(isCard));
        tabPaypal?.setAttribute('aria-selected', String(!isCard));
        // Hide the manual Complete Purchase button when PayPal is the
        // active method — PayPal's own button finalises the order.
        if (completeBtn) completeBtn.style.display = isCard ? '' : 'none';
        if (!isCard) renderPaypalButtons();
    }
    tabCard?.addEventListener('click', () => setPaymentMethod('card'));
    tabPaypal?.addEventListener('click', () => setPaymentMethod('paypal'));

    function renderPaypalButtons() {
        if (paypalRendered) return;
        if (typeof window.paypal === 'undefined') {
            const note = document.createElement('p');
            note.className = 'paypal-note';
            note.style.color = '#f87171';
            note.textContent = "PayPal SDK didn't load — check your network or ad-blocker.";
            paypalPane?.prepend(note);
            return;
        }
        paypalRendered = true;
        window.paypal.Buttons({
            style: { layout: 'vertical', color: 'gold', shape: 'rect', label: 'paypal' },
            // Validate shipping + terms before opening the PayPal popup so
            // the buyer gets the same gating the card flow has.
            onClick: (_data, actions) => {
                if (!validateCheckout('paypal')) {
                    alert('Please complete all required shipping fields and accept the terms before paying with PayPal.');
                    return actions.reject();
                }
                return actions.resolve();
            },
            createOrder: (_data, actions) => {
                const subtotal = Number(draft.price || 0);
                const shipping = getSelectedShipping();
                const total = (subtotal + shipping).toFixed(2);
                return actions.order.create({
                    purchase_units: [{
                        description: [draft.productName, draft.colorway].filter(Boolean).join(' - ') || 'Price Pulse order',
                        amount: { value: total, currency_code: 'GBP' },
                    }],
                });
            },
            onApprove: async (_data, actions) => {
                try {
                    const details = await actions.order.capture();
                    completePurchase({
                        paymentMethod: 'paypal',
                        paypalOrderId: details?.id || null,
                        paypalPayerEmail: details?.payer?.email_address || null,
                    });
                } catch (err) {
                    alert('PayPal capture failed — order not placed.');
                }
            },
            onError: (err) => {
                console.error('[PP] PayPal error:', err);
                alert('Something went wrong with PayPal — try again or use the Card option.');
            },
        }).render('#paypal-button-container');
    }

    loadBuyerDefaults();
    renderTotals();
    if (completeBtn) completeBtn.disabled = true;
    renderTopbarBasketCount();

    window.addEventListener('storage', event => {
        if (event.key === 'basketItems') {
            renderTopbarBasketCount();
        }
    });
});