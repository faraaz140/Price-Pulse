document.addEventListener('DOMContentLoaded', () => {
    function setupQuickLogoutButton() {
        const topbar = document.querySelector('.topbar');
        if (!topbar) return;

        if (document.getElementById('seller-topbar-logout-btn')) return;

        const quickLogoutBtn = document.createElement('button');
        quickLogoutBtn.type = 'button';
        quickLogoutBtn.id = 'seller-topbar-logout-btn';
        quickLogoutBtn.className = 'seller-topbar-logout-btn';
        quickLogoutBtn.textContent = 'Log Out';

        quickLogoutBtn.addEventListener('click', () => {
            localStorage.removeItem('userRole');
            localStorage.removeItem('userName');
            window.location.href = 'login.html';
        });

        topbar.appendChild(quickLogoutBtn);
    }

    setupQuickLogoutButton();

    function setupSidebarBrandRedirect() {
        const brand = document.querySelector('.sidebar-brand');
        if (!brand) return;

        brand.style.cursor = 'pointer';
        brand.setAttribute('role', 'link');
        brand.setAttribute('tabindex', '0');

        const goHome = () => {
            window.location.href = 'index.html';
        };

        brand.addEventListener('click', goHome);
        brand.addEventListener('keydown', event => {
            if (event.key === 'Enter' || event.key === ' ') {
                event.preventDefault();
                goHome();
            }
        });
    }

    setupSidebarBrandRedirect();

    function getStoredSellerMessages() {
        try {
            const raw = localStorage.getItem('sellerMessages');
            const parsed = raw ? JSON.parse(raw) : [];
            return Array.isArray(parsed) ? parsed : [];
        } catch (error) {
            return [];
        }
    }

    function getCurrentSellerName() {
        return (localStorage.getItem('userName') || 'SneakerVault').trim();
    }

    function getSellerMessages() {
        const sellerName = getCurrentSellerName().toLowerCase();
        return getStoredSellerMessages().filter(message => {
            return (message.sellerName || '').trim().toLowerCase() === sellerName;
        });
    }

    function getStoredSellerReviews() {
        try {
            const raw = localStorage.getItem('sellerReviews');
            const parsed = raw ? JSON.parse(raw) : [];
            return Array.isArray(parsed) ? parsed : [];
        } catch (error) {
            return [];
        }
    }

    function getSellerReviews() {
        const sellerName = getCurrentSellerName().toLowerCase();
        return getStoredSellerReviews().filter(review => {
            return (review.sellerName || '').trim().toLowerCase() === sellerName;
        });
    }

    function getStoredPayoutHistory() {
        try {
            const raw = localStorage.getItem('sellerPayoutHistory');
            const parsed = raw ? JSON.parse(raw) : [];
            return Array.isArray(parsed) ? parsed : [];
        } catch (error) {
            return [];
        }
    }

    function normalizeDate(value) {
        if (!value) return Date.now();
        const parsed = new Date(value);
        return Number.isNaN(parsed.getTime()) ? Date.now() : parsed.getTime();
    }

    function getSeenKey() {
        return 'sellerNotificationsSeenAt:' + getCurrentSellerName().toLowerCase();
    }

    function getNotificationsSeenAt() {
        const raw = localStorage.getItem(getSeenKey());
        const parsed = Number(raw);
        return Number.isFinite(parsed) ? parsed : 0;
    }

    function markNotificationsAsSeen() {
        localStorage.setItem(getSeenKey(), String(Date.now()));
    }

    function formatMessageTime(isoTime) {
        const parsed = new Date(isoTime);
        if (Number.isNaN(parsed.getTime())) return 'Just now';

        return parsed.toLocaleString('en-GB', {
            day: '2-digit',
            month: 'short',
            hour: '2-digit',
            minute: '2-digit'
        });
    }

    function escapeHtml(value) {
        return String(value || '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function buildRepliesMarkup(replies) {
        if (!Array.isArray(replies) || !replies.length) return '';
        return `<div class="message-replies">` + replies.map(reply => `
            <div class="message-reply">
                <div class="message-reply-top">
                    <strong>${escapeHtml(reply.from || 'Seller')}</strong>
                    <span>${escapeHtml(formatMessageTime(reply.sentAt))}</span>
                </div>
                <p>${escapeHtml(reply.text || '')}</p>
            </div>
        `).join('') + `</div>`;
    }

    function buildMessagesMarkup(messages, opts = {}) {
        const { showReplyButton = true } = opts;
        if (!messages.length) {
            return '<div class="message-empty">No buyer messages yet.</div>';
        }

        return messages.slice(0, 20).map(message => {
            const safeId = escapeHtml(String(message.id));
            const replyButton = showReplyButton
                ? `<button type="button" class="message-reply-btn" data-message-id="${safeId}">Reply</button>`
                : '';
            return `
                <article class="message-item" data-message-id="${safeId}">
                    <div class="message-item-top">
                        <strong>${escapeHtml(message.buyerName || 'Buyer')}</strong>
                        <span>${escapeHtml(formatMessageTime(message.sentAt))}</span>
                    </div>
                    <div class="message-item-meta">${escapeHtml(message.productName || 'Sneaker Listing')} • Size: ${escapeHtml(message.selectedSize || 'Not selected')}</div>
                    <p>${escapeHtml(message.message || '')}</p>
                    ${buildRepliesMarkup(message.replies)}
                    <div class="message-actions">
                        ${replyButton}
                        <button type="button" class="message-delete-btn" data-message-id="${safeId}">Delete</button>
                    </div>
                </article>
            `;
        }).join('');
    }

    function saveSellerMessages(messages) {
        localStorage.setItem('sellerMessages', JSON.stringify(messages));
    }

    function handleReplyClick(messageId) {
        const text = prompt('Reply to this buyer:');
        if (!text || !text.trim()) return;

        const all = getStoredSellerMessages();
        const idx = all.findIndex(m => String(m.id) === String(messageId));
        if (idx === -1) return;

        const replies = Array.isArray(all[idx].replies) ? all[idx].replies : [];
        replies.push({
            id: Date.now(),
            from: getCurrentSellerName(),
            text: text.trim(),
            sentAt: new Date().toISOString(),
        });
        all[idx].replies = replies;
        saveSellerMessages(all);
        renderMessages();
    }

    function handleDeleteClick(messageId) {
        if (!confirm('Delete this message and all its replies? This cannot be undone.')) return;
        const all = getStoredSellerMessages();
        const next = all.filter(m => String(m.id) !== String(messageId));
        if (next.length === all.length) return;
        saveSellerMessages(next);
        renderMessages();
    }

    function getSidebarMessageButton() {
        return Array.from(document.querySelectorAll('.sidebar-nav .nav-item')).find(button => {
            return button.querySelector('.bi-chat-dots');
        }) || null;
    }

    function getTopbarMessageButton() {
        return Array.from(document.querySelectorAll('.topbar-icons .icon-btn')).find(button => {
            return button.querySelector('.bi-chat-square-dots');
        }) || null;
    }

    function getTopbarBellButton() {
        return Array.from(document.querySelectorAll('.topbar-icons .icon-btn')).find(button => {
            return button.querySelector('.bi-bell');
        }) || null;
    }

    function ensureDrawer() {
        let overlay = document.getElementById('seller-message-drawer-overlay');
        if (overlay) return overlay;

        overlay = document.createElement('div');
        overlay.id = 'seller-message-drawer-overlay';
        overlay.innerHTML = `
            <aside id="seller-message-drawer" aria-label="Seller messages">
                <div class="seller-message-drawer-header">
                    <div>
                        <h3>Buyer Messages</h3>
                        <p>Latest questions from buyers about your listings</p>
                    </div>
                    <button type="button" id="close-seller-message-drawer" aria-label="Close messages">×</button>
                </div>
                <div id="seller-message-drawer-list" class="seller-messages-list"></div>
            </aside>
        `;

        document.body.appendChild(overlay);

        overlay.addEventListener('click', event => {
            if (event.target === overlay) {
                overlay.classList.remove('open');
            }
        });

        overlay.querySelector('#close-seller-message-drawer').addEventListener('click', () => {
            overlay.classList.remove('open');
        });

        // Reply/Delete clicks inside the drawer are handled by the global
        // document listener registered once below — no per-drawer listener
        // here, which previously fired twice for the same click.

        return overlay;
    }

    function ensureNotificationDrawer() {
        let overlay = document.getElementById('seller-notification-drawer-overlay');
        if (overlay) return overlay;

        overlay = document.createElement('div');
        overlay.id = 'seller-notification-drawer-overlay';
        overlay.innerHTML = `
            <aside id="seller-notification-drawer" aria-label="Seller notifications">
                <div class="seller-notification-drawer-header">
                    <div>
                        <h3>Notifications</h3>
                        <p>Recent alerts about your listings and account</p>
                    </div>
                    <button type="button" id="close-seller-notification-drawer" aria-label="Close notifications">×</button>
                </div>
                <div id="seller-notification-drawer-list" class="seller-notification-list"></div>
            </aside>
        `;

        document.body.appendChild(overlay);

        overlay.addEventListener('click', event => {
            if (event.target === overlay) {
                overlay.classList.remove('open');
            }
        });

        overlay.querySelector('#close-seller-notification-drawer').addEventListener('click', () => {
            overlay.classList.remove('open');
        });

        return overlay;
    }

    function getNotificationEvents() {
        const messageEvents = getSellerMessages().map(message => ({
            type: 'message',
            title: 'New buyer message',
            detail: `${message.buyerName || 'Buyer'} asked about ${message.productName || 'your listing'}.`,
            at: normalizeDate(message.sentAt)
        }));

        const reviewEvents = getSellerReviews().map(review => ({
            type: 'review',
            title: 'New seller review',
            detail: `${review.buyerName || 'A buyer'} left ${review.rating || 0}/5 on ${review.productName || 'a listing'}.`,
            at: normalizeDate(review.reviewedAt)
        }));

        const payoutEvents = getStoredPayoutHistory()
            .filter(payout => String(payout.status || '').toLowerCase() === 'pending')
            .map(payout => ({
                type: 'payout',
                title: 'Payout pending',
                detail: `${payout.methodName || 'Payout method'} is processing ${payout.amount ? '£' + payout.amount : 'a payout'}.`,
                at: normalizeDate(payout.createdAt || payout.updatedAt || payout.date)
            }));

        return [...messageEvents, ...reviewEvents, ...payoutEvents]
            .sort((a, b) => b.at - a.at)
            .slice(0, 25);
    }

    function getRelativeTime(timestamp) {
        const diffMs = Date.now() - timestamp;
        if (diffMs < 60 * 1000) return 'Just now';
        const mins = Math.floor(diffMs / (60 * 1000));
        if (mins < 60) return mins + 'm ago';
        const hours = Math.floor(mins / 60);
        if (hours < 24) return hours + 'h ago';
        const days = Math.floor(hours / 24);
        if (days < 7) return days + 'd ago';
        return new Date(timestamp).toLocaleDateString('en-GB', { day: '2-digit', month: 'short' });
    }

    function buildNotificationMarkup(events) {
        if (!events.length) {
            return '<div class="notification-empty">No new notifications right now.</div>';
        }

        return events.map(event => {
            return `
                <article class="notification-item ${event.type}">
                    <div class="notification-item-top">
                        <strong>${escapeHtml(event.title)}</strong>
                        <span>${escapeHtml(getRelativeTime(event.at))}</span>
                    </div>
                    <p>${escapeHtml(event.detail)}</p>
                </article>
            `;
        }).join('');
    }

    function renderNotifications() {
        const events = getNotificationEvents();
        const seenAt = getNotificationsSeenAt();
        const unreadCount = events.filter(event => event.at > seenAt).length;
        const bellButton = getTopbarBellButton();
        const overlay = ensureNotificationDrawer();
        const notificationList = overlay.querySelector('#seller-notification-drawer-list');

        notificationList.innerHTML = buildNotificationMarkup(events);

        if (bellButton) {
            let badge = bellButton.querySelector('.notif-badge');
            if (!badge) {
                badge = document.createElement('span');
                badge.className = 'notif-badge';
                bellButton.appendChild(badge);
            }

            badge.textContent = String(unreadCount);
            badge.style.display = unreadCount ? 'inline-flex' : 'none';
        }
    }

    function renderMessages() {
        const messages = getSellerMessages();
        const sidebarButton = getSidebarMessageButton();
        const topbarButton = getTopbarMessageButton();
        const overviewList = document.getElementById('seller-messages-list');
        const overlay = ensureDrawer();
        const drawerList = overlay.querySelector('#seller-message-drawer-list');

        if (overviewList) {
            overviewList.innerHTML = buildMessagesMarkup(messages);
        }

        drawerList.innerHTML = buildMessagesMarkup(messages);

        const applyBadgeCount = (button, badgeClass) => {
            if (!button) return;

            let badge = button.querySelector('.badge, .notif-badge');
            if (!badge) {
                badge = document.createElement('span');
                badge.className = badgeClass;
                button.appendChild(badge);
            }

            badge.textContent = String(messages.length);
            badge.style.display = messages.length ? 'inline-flex' : 'none';
        };

        applyBadgeCount(sidebarButton, 'badge');
        applyBadgeCount(topbarButton, 'notif-badge');
    }

    function openDrawer() {
        renderMessages();
        ensureDrawer().classList.add('open');
    }

    function openNotificationsDrawer() {
        renderNotifications();
        markNotificationsAsSeen();
        renderNotifications();
        ensureNotificationDrawer().classList.add('open');
    }

    const sidebarButton = getSidebarMessageButton();
    const topbarButton = getTopbarMessageButton();
    const bellButton = getTopbarBellButton();

    [sidebarButton, topbarButton].forEach(button => {
        if (!button) return;
        button.addEventListener('click', event => {
            event.preventDefault();
            openDrawer();
        });
    });

    if (bellButton) {
        bellButton.addEventListener('click', event => {
            event.preventDefault();
            openNotificationsDrawer();
        });
    }

    // Single delegated handler for Reply + Delete across the inline
    // dashboard list AND the slide-in drawer.
    document.addEventListener('click', event => {
        const replyBtn = event.target.closest('.message-reply-btn');
        if (replyBtn) {
            event.preventDefault();
            handleReplyClick(replyBtn.dataset.messageId);
            return;
        }
        const deleteBtn = event.target.closest('.message-delete-btn');
        if (deleteBtn) {
            event.preventDefault();
            handleDeleteClick(deleteBtn.dataset.messageId);
        }
    });

    window.addEventListener('storage', event => {
        if (event.key === 'sellerMessages' || event.key === 'sellerReviews' || event.key === 'sellerPayoutHistory') {
            renderMessages();
            renderNotifications();
        }
    });

    renderMessages();
    renderNotifications();
});