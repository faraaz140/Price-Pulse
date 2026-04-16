document.addEventListener('DOMContentLoaded', () => {
    const STORAGE_KEYS = {
        methods: 'sellerPayoutMethods',
        history: 'sellerPayoutHistory',
        summary: 'sellerPayoutSummary'
    };

    const defaultMethods = [
        {
            id: 'paypal-default',
            type: 'paypal',
            name: 'PayPal',
            detail: 'seller@example.com',
            isPrimary: true
        },
        {
            id: 'bank-default',
            type: 'bank',
            name: 'Bank Transfer',
            detail: '****1234',
            isPrimary: false
        }
    ];

    const defaultHistory = [
        {
            id: 'PAYOUT-1',
            date: '15 Mar 2026',
            amount: 937,
            methodType: 'paypal',
            methodName: 'PayPal',
            status: 'pending'
        },
        {
            id: 'PAYOUT-2',
            date: '15 Feb 2026',
            amount: 1245,
            methodType: 'paypal',
            methodName: 'PayPal',
            status: 'completed'
        },
        {
            id: 'PAYOUT-3',
            date: '15 Jan 2026',
            amount: 892,
            methodType: 'bank',
            methodName: 'Bank Transfer',
            status: 'completed'
        }
    ];

    const defaultSummary = {
        availableBalance: 937,
        pendingPayouts: 937,
        totalPaidOut: 2137
    };

    function readJson(key, fallback) {
        try {
            const raw = localStorage.getItem(key);
            if (!raw) return fallback;
            const parsed = JSON.parse(raw);
            return parsed ?? fallback;
        } catch (error) {
            return fallback;
        }
    }

    function writeJson(key, value) {
        localStorage.setItem(key, JSON.stringify(value));
    }

    function initializeStorage() {
        if (!localStorage.getItem(STORAGE_KEYS.methods)) {
            writeJson(STORAGE_KEYS.methods, defaultMethods);
        }

        if (!localStorage.getItem(STORAGE_KEYS.history)) {
            writeJson(STORAGE_KEYS.history, defaultHistory);
        }

        if (!localStorage.getItem(STORAGE_KEYS.summary)) {
            writeJson(STORAGE_KEYS.summary, defaultSummary);
        }
    }

    function getMethods() {
        return readJson(STORAGE_KEYS.methods, defaultMethods);
    }

    function saveMethods(methods) {
        writeJson(STORAGE_KEYS.methods, methods);
    }

    function getHistory() {
        return readJson(STORAGE_KEYS.history, defaultHistory);
    }

    function saveHistory(history) {
        writeJson(STORAGE_KEYS.history, history);
    }

    function getSummary() {
        return readJson(STORAGE_KEYS.summary, defaultSummary);
    }

    function saveSummary(summary) {
        writeJson(STORAGE_KEYS.summary, summary);
    }

    function formatCurrency(amount) {
        return '£' + Number(amount || 0).toLocaleString('en-GB');
    }

    function getMethodIcon(type) {
        if (type === 'bank') {
            return '<div class="pay-method-icon purple"><i class="bi bi-bank"></i></div>';
        }

        return '<div class="pay-method-icon blue"><i class="bi bi-credit-card"></i></div>';
    }

    function renderSummary() {
        const summary = getSummary();
        const availableBalanceEl = document.getElementById('available-balance-amount');
        const pendingPayoutsEl = document.getElementById('pending-payouts-amount');
        const totalPaidOutEl = document.getElementById('total-paid-out-amount');
        const pendingSubtextEl = document.getElementById('pending-payouts-subtext');

        if (availableBalanceEl) availableBalanceEl.textContent = formatCurrency(summary.availableBalance);
        if (pendingPayoutsEl) pendingPayoutsEl.textContent = formatCurrency(summary.pendingPayouts);
        if (totalPaidOutEl) totalPaidOutEl.textContent = formatCurrency(summary.totalPaidOut);
        if (pendingSubtextEl) {
            pendingSubtextEl.textContent = summary.pendingPayouts > 0 ? 'Processing soon' : 'No payouts in progress';
        }
    }

    function renderMethods() {
        const methodsList = document.getElementById('payout-methods-list');
        if (!methodsList) return;

        const methods = getMethods();
        methodsList.innerHTML = methods.map(method => {
            const classes = method.isPrimary ? 'pay-method primary-method' : 'pay-method';
            const action = method.isPrimary
                ? '<span class="primary-badge">Primary</span>'
                : `<button class="set-primary-link" type="button" data-method-id="${method.id}">Set as Primary</button>`;

            return `
                <div class="${classes}">
                    ${getMethodIcon(method.type)}
                    <div>
                        <div class="pay-method-name">${method.name}</div>
                        <div class="pay-method-sub">${method.detail}</div>
                    </div>
                    ${action}
                </div>
            `;
        }).join('');

        methodsList.querySelectorAll('.set-primary-link').forEach(button => {
            button.addEventListener('click', () => {
                setPrimaryMethod(button.dataset.methodId);
            });
        });
    }

    function renderHistory() {
        const historyBody = document.getElementById('payout-history-body');
        if (!historyBody) return;

        const history = getHistory();
        historyBody.innerHTML = history.map(item => {
            const icon = item.methodType === 'bank' ? 'bi-bank' : 'bi-credit-card';
            return `
                <tr>
                    <td>${item.date}</td>
                    <td class="pay-amount">${formatCurrency(item.amount)}</td>
                    <td>
                        <div class="pay-method-cell">
                            <i class="bi ${icon}"></i> ${item.methodName}
                        </div>
                    </td>
                    <td><span class="pay-status-badge ${item.status}">${item.status.charAt(0).toUpperCase() + item.status.slice(1)}</span></td>
                    <td class="pay-txid">${item.id}</td>
                </tr>
            `;
        }).join('');
    }

    function renderPayoutsPage() {
        renderSummary();
        renderMethods();
        renderHistory();
    }

    function setPrimaryMethod(methodId) {
        const methods = getMethods().map(method => ({
            ...method,
            isPrimary: method.id === methodId
        }));

        saveMethods(methods);
        renderMethods();
    }

    function openModal() {
        document.getElementById('payout-method-modal-overlay')?.classList.add('open');
    }

    function closeModal() {
        const form = document.getElementById('add-payout-method-form');
        form?.reset();
        document.getElementById('payout-method-modal-overlay')?.classList.remove('open');
    }

    function buildMethodName(type, name) {
        const trimmed = name.trim();
        if (trimmed) return trimmed;
        return type === 'bank' ? 'Bank Transfer' : 'PayPal';
    }

    function addMethod(event) {
        event.preventDefault();

        const type = document.getElementById('payout-method-type').value;
        const name = buildMethodName(type, document.getElementById('payout-method-name').value);
        const detail = document.getElementById('payout-method-detail').value.trim();
        const makePrimary = document.getElementById('payout-method-primary').checked;

        if (!detail) {
            alert('Please enter the account detail for this payout method.');
            return;
        }

        const methods = getMethods().map(method => ({
            ...method,
            isPrimary: makePrimary ? false : method.isPrimary
        }));

        methods.push({
            id: 'method-' + Date.now(),
            type,
            name,
            detail,
            isPrimary: makePrimary || methods.every(method => !method.isPrimary)
        });

        saveMethods(methods);
        renderMethods();
        closeModal();
    }

    function requestPayout() {
        const summary = getSummary();
        const methods = getMethods();
        const primaryMethod = methods.find(method => method.isPrimary);

        if (!primaryMethod) {
            alert('Please set a primary payout method first.');
            return;
        }

        if (summary.availableBalance <= 0) {
            alert('There is no available balance to pay out right now.');
            return;
        }

        const payoutAmount = summary.availableBalance;
        const updatedSummary = {
            availableBalance: 0,
            pendingPayouts: summary.pendingPayouts + payoutAmount,
            totalPaidOut: summary.totalPaidOut
        };
        saveSummary(updatedSummary);

        const history = getHistory();
        history.unshift({
            id: 'PAYOUT-' + (history.length + 1),
            date: new Date().toLocaleDateString('en-GB', {
                day: '2-digit',
                month: 'short',
                year: 'numeric'
            }),
            amount: payoutAmount,
            methodType: primaryMethod.type,
            methodName: primaryMethod.name,
            status: 'pending'
        });
        saveHistory(history);

        renderPayoutsPage();
        alert('Payout request submitted to ' + primaryMethod.name + '.');
    }

    initializeStorage();
    renderPayoutsPage();

    document.getElementById('add-method-btn')?.addEventListener('click', openModal);
    document.getElementById('close-payout-modal-btn')?.addEventListener('click', closeModal);
    document.getElementById('cancel-payout-modal-btn')?.addEventListener('click', closeModal);
    document.getElementById('add-payout-method-form')?.addEventListener('submit', addMethod);
    document.getElementById('request-payout-btn')?.addEventListener('click', requestPayout);
    document.getElementById('payout-method-modal-overlay')?.addEventListener('click', event => {
        if (event.target.id === 'payout-method-modal-overlay') {
            closeModal();
        }
    });
});