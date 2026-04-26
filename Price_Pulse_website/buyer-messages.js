/* Buyer-facing view of the same sellerMessages localStorage thread.
 * Opens a slide-in drawer showing every message this buyer has sent,
 * along with any replies the seller has posted from their dashboard. */
(() => {
    function escapeHtml(value) {
        return String(value || '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function formatMessageTime(isoTime) {
        const parsed = new Date(isoTime);
        if (Number.isNaN(parsed.getTime())) return 'Just now';
        return parsed.toLocaleString('en-GB', {
            day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit',
        });
    }

    function getStoredMessages() {
        try {
            const raw = localStorage.getItem('sellerMessages');
            const parsed = raw ? JSON.parse(raw) : [];
            return Array.isArray(parsed) ? parsed : [];
        } catch (_) {
            return [];
        }
    }

    function currentBuyerName() {
        return (localStorage.getItem('userName') || 'Buyer').trim();
    }

    function getMessagesForBuyer() {
        const buyer = currentBuyerName().toLowerCase();
        return getStoredMessages().filter(m =>
            (m.buyerName || '').trim().toLowerCase() === buyer
        );
    }

    function unreadReplyCount() {
        const seen = Number(localStorage.getItem('buyerRepliesSeenAt:' + currentBuyerName().toLowerCase())) || 0;
        let count = 0;
        for (const m of getMessagesForBuyer()) {
            for (const reply of (m.replies || [])) {
                if (new Date(reply.sentAt).getTime() > seen) count += 1;
            }
        }
        return count;
    }

    function markRepliesSeen() {
        localStorage.setItem(
            'buyerRepliesSeenAt:' + currentBuyerName().toLowerCase(),
            String(Date.now())
        );
    }

    function buildMessageCard(message) {
        const replies = Array.isArray(message.replies) ? message.replies : [];
        const repliesHtml = replies.length
            ? `<div class="message-replies">` + replies.map(reply => `
                <div class="message-reply">
                    <div class="message-reply-top">
                        <strong>${escapeHtml(reply.from || message.sellerName || 'Seller')}</strong>
                        <span>${escapeHtml(formatMessageTime(reply.sentAt))}</span>
                    </div>
                    <p>${escapeHtml(reply.text || '')}</p>
                </div>
            `).join('') + `</div>`
            : `<div class="message-awaiting">Waiting for ${escapeHtml(message.sellerName || 'the seller')} to reply…</div>`;

        const safeId = escapeHtml(String(message.id));

        return `
            <article class="message-item" data-message-id="${safeId}">
                <div class="message-item-top">
                    <strong>You → ${escapeHtml(message.sellerName || 'Seller')}</strong>
                    <span>${escapeHtml(formatMessageTime(message.sentAt))}</span>
                </div>
                <div class="message-item-meta">${escapeHtml(message.productName || 'Sneaker Listing')} • Size: ${escapeHtml(message.selectedSize || 'Not selected')}</div>
                <p>${escapeHtml(message.message || '')}</p>
                ${repliesHtml}
                <div class="message-actions">
                    <button type="button" class="buyer-message-delete-btn" data-message-id="${safeId}">Delete</button>
                </div>
            </article>
        `;
    }

    function handleDeleteClick(messageId) {
        if (!confirm('Delete this message and all replies? This cannot be undone.')) return;
        const all = getStoredMessages();
        const next = all.filter(m => String(m.id) !== String(messageId));
        if (next.length === all.length) return;
        localStorage.setItem('sellerMessages', JSON.stringify(next));
        render();
        updateBadge(document.getElementById('buyer-messages-btn'));
    }

    function ensureDrawer() {
        let overlay = document.getElementById('buyer-message-drawer-overlay');
        if (overlay) return overlay;

        overlay = document.createElement('div');
        overlay.id = 'buyer-message-drawer-overlay';
        overlay.innerHTML = `
            <aside id="buyer-message-drawer" aria-label="Your messages">
                <div class="buyer-message-drawer-header">
                    <div>
                        <h3>Your Messages</h3>
                        <p>Conversations with sellers about their listings</p>
                    </div>
                    <button type="button" id="close-buyer-message-drawer" aria-label="Close messages">×</button>
                </div>
                <div id="buyer-message-drawer-list" class="seller-messages-list"></div>
            </aside>
        `;
        document.body.appendChild(overlay);

        overlay.addEventListener('click', event => {
            if (event.target === overlay) overlay.classList.remove('open');
        });
        overlay.querySelector('#close-buyer-message-drawer').addEventListener('click', () => {
            overlay.classList.remove('open');
        });
        return overlay;
    }

    function render() {
        const list = document.querySelector('#buyer-message-drawer-list');
        if (!list) return;
        const messages = getMessagesForBuyer();
        if (!messages.length) {
            list.innerHTML = '<div class="message-empty">No messages yet. Open a sneaker listing and tap “Message Seller” to start one.</div>';
            return;
        }
        list.innerHTML = messages.map(buildMessageCard).join('');
    }

    function updateBadge(btn) {
        if (!btn) return;
        let badge = btn.querySelector('.buyer-msg-badge');
        const count = unreadReplyCount();
        if (!badge) {
            badge = document.createElement('span');
            badge.className = 'buyer-msg-badge';
            btn.appendChild(badge);
        }
        badge.textContent = String(count);
        badge.style.display = count ? 'inline-flex' : 'none';
    }

    function openDrawer() {
        ensureDrawer();
        render();
        document.getElementById('buyer-message-drawer-overlay').classList.add('open');
        markRepliesSeen();
        updateBadge(document.getElementById('buyer-messages-btn'));
    }

    function init() {
        const btn = document.getElementById('buyer-messages-btn');
        if (!btn) return;
        ensureDrawer();
        updateBadge(btn);
        btn.addEventListener('click', event => {
            event.preventDefault();
            openDrawer();
        });

        // Delegated handler for the Delete button inside the drawer.
        document.addEventListener('click', event => {
            const deleteBtn = event.target.closest('.buyer-message-delete-btn');
            if (!deleteBtn) return;
            event.preventDefault();
            handleDeleteClick(deleteBtn.dataset.messageId);
        });

        window.addEventListener('storage', event => {
            if (event.key === 'sellerMessages') {
                updateBadge(btn);
                if (document.getElementById('buyer-message-drawer-overlay')?.classList.contains('open')) {
                    render();
                }
            }
        });
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
