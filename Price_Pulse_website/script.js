document.addEventListener('DOMContentLoaded', () => {
    function setupLogoHomeButton() {
        // Turn the logo into a simple home button on every page.
        const logo = document.getElementById('logo');
        if (!logo) return;

        logo.setAttribute('role', 'button');
        logo.setAttribute('tabindex', '0');
        logo.setAttribute('aria-label', 'Go back to the homepage');
        logo.setAttribute('title', 'Back to homepage');

        const goHome = () => {
            window.location.href = 'index.html';
        };

        logo.addEventListener('click', goHome);
        logo.addEventListener('keydown', event => {
            if (event.key === 'Enter' || event.key === ' ') {
                event.preventDefault();
                goHome();
            }
        });
    }

    // Everything runs after the page is ready so selectors and buttons actually exist.
    function setupBrowseFilters() {
        // This is the product grid that holds all sneaker cards.
        const productsGrid = document.querySelector('.products-grid');
        // If we're not on a listing page, just skip this whole setup.
        if (!productsGrid) return;

        // Grab all filter inputs from the page.
        const searchInput = document.getElementById('search-input');
        const sizeFilter = document.getElementById('size-filter');
        const colorFilter = document.getElementById('color-filter');
        const genderFilter = document.getElementById('gender-filter');
        // Some pages call this brand, others call it category, so we support both ids.
        const brandFilter = document.getElementById('brand-filter') || document.getElementById('category-filter');
        const sortDropdown = document.getElementById('sort-dropdown');
        // Reset button returns every filter back to default values.
        const resetFiltersBtn = document.getElementById('reset-filters-btn');

        // Convert NodeList to a real array so array methods are easy to use.
        const cardLinks = Array.from(productsGrid.querySelectorAll('.product-card-link'));
        // No cards means nothing to filter or sort.
        if (!cardLinks.length) return;

        // Build one clean data object per product card so filtering/sorting stays simple.
        const cardData = cardLinks.map((link, index) => {
            // Each link wraps a visual card with brand/model/price text.
            const card = link.querySelector('.product-card');
            const brand = card?.querySelector('.brand')?.textContent.trim() || '';
            const model = card?.querySelector('h4')?.textContent.trim() || '';
            const colorway = card?.querySelector('.colorway')?.textContent.trim() || '';
            const priceText = card?.querySelector('.price')?.textContent || '';
            // Strip symbols like £ and turn into a number we can sort by.
            const price = parseFloat(priceText.replace(/[^0-9.]/g, '')) || 0;
            // Explicit tags from HTML data-* take priority when present.
            const explicitGender = (link.dataset.gender || '').trim().toLowerCase();
            const explicitBrand = (link.dataset.brand || '').trim().toLowerCase();

            return {
                link,
                // Key helps us match card data with entries from listings.json.
                key: (brand + '|' + model + '|' + colorway).toLowerCase(),
                brand,
                model,
                colorway,
                price,
                // Keep original position so we can restore "popular/default" order.
                originalIndex: index,
                // These fields get enriched later from listings.json.
                sizes: [],
                releaseYear: 0,
                inferredGender: inferGender(model, colorway),
                explicitGender,
                explicitBrand
            };
        });

        function inferGender(model, colorway) {
            // Quick keyword-based guess for cards that don't have an explicit gender tag.
            const text = (model + ' ' + colorway).toLowerCase();
            if (/(women|womens|wmns|ladies|girl|pink velvet|barely orange)/.test(text)) return 'women';
            if (/(jordan|travis|yeezy)/.test(text)) return 'men';
            return 'unisex';
        }

        function normalizeValue(value) {
            // Tiny helper so string comparisons stay consistent.
            return String(value || '').trim().toLowerCase();
        }

        function hydrateFromListings() {
            // Pull in extra data (like sizes/release year) from listings.json when available.
            return fetch('listings.json')
                .then(response => {
                    if (!response.ok) throw new Error('Failed to load listings data');
                    return response.json();
                })
                .then(data => {
                    // Fast lookup by sneaker id.
                    const sneakersById = new Map((data.sneakers || []).map(s => [s.sneakerId, s]));
                    // Map product key -> set of available sizes.
                    const sizeMap = new Map();

                    (data.listings || []).forEach(listing => {
                        // Connect listing back to sneaker details.
                        const sneaker = sneakersById.get(listing.sneakerId);
                        if (!sneaker) return;

                        const key = (sneaker.brand + '|' + sneaker.model + '|' + sneaker.colorway).toLowerCase();
                        // Create a set lazily so we avoid duplicate sizes.
                        if (!sizeMap.has(key)) sizeMap.set(key, new Set());
                        sizeMap.get(key).add(String(listing.size));
                    });

                    cardData.forEach(item => {
                        // Find matching sneaker metadata for this card.
                        const matched = (data.sneakers || []).find(s => {
                            const sneakerKey = (s.brand + '|' + s.model + '|' + s.colorway).toLowerCase();
                            return sneakerKey === item.key;
                        });

                        if (matched) {
                            item.releaseYear = Number(matched.releaseYear) || 0;
                        }

                        const sizes = sizeMap.get(item.key);
                        if (sizes) {
                            // Convert set back to array for easier includes() checks.
                            item.sizes = Array.from(sizes);
                        }
                    });
                })
                .catch(() => {
                    // Keep filtering functional even if listings.json is unavailable.
                });
        }

        async function hydrateMonthlyChangeFromHistory() {
            await Promise.all(
                cardData.map(async item => {
                    const card = item.link.querySelector('.product-card');
                    const changeEl = card?.querySelector('.price-change');
                    const priceEl = card?.querySelector('.price');
                    const rangeEl = card?.querySelector('.range');
                    const avgEl = card?.querySelector('.avg');
                    if (!changeEl || !priceEl || !rangeEl || !avgEl) return;

                    try {
                        const response = await fetch('http://127.0.0.1:5000/history', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({
                                brand: item.brand,
                                sneaker_name: item.model
                            }),
                            signal: AbortSignal.timeout(5000)
                        });

                        if (!response.ok) return;
                        const data = await response.json();
                        const prices = Array.isArray(data.prices)
                            ? data.prices.map(v => Number(v)).filter(v => Number.isFinite(v))
                            : [];

                        if (prices.length < 2) return;

                        const latest = prices[prices.length - 1];
                        const previous = prices[prices.length - 2];
                        const delta = latest - previous;
                        const minPrice = Math.min(...prices);
                        const maxPrice = Math.max(...prices);
                        const avgPrice = prices.reduce((a, b) => a + b, 0) / prices.length;

                        // Update displayed market stats using historical monthly series.
                        priceEl.textContent = `£${Math.round(latest)}`;
                        rangeEl.textContent = `£${Math.round(minPrice)} → £${Math.round(maxPrice)}`;
                        avgEl.textContent = `Avg: £${Math.round(avgPrice)}`;

                        // Keep sort price in sync with refreshed visible price.
                        item.price = latest;

                        const absDelta = Math.abs(delta);
                        const formattedDelta = absDelta >= 10
                            ? Math.round(absDelta).toString()
                            : absDelta.toFixed(2);
                        const sign = delta >= 0 ? '+' : '-';

                        changeEl.textContent = `${sign}£${formattedDelta}`;
                        changeEl.classList.remove('up', 'down');
                        changeEl.classList.add(delta >= 0 ? 'up' : 'down');
                    } catch {
                        // Keep existing static delta if history API is unavailable.
                    }
                })
            );
        }

        function filterAndSortCards() {
            // Read current filter controls each time before recalculating visible items.
            const query = (searchInput?.value || '').trim().toLowerCase();
            const selectedSize = sizeFilter?.value || 'all';
            const selectedColor = colorFilter?.value || 'all';
            const selectedGender = genderFilter?.value || 'all';
            const selectedBrand = normalizeValue(brandFilter?.value || 'all');
            const selectedSort = sortDropdown?.value || 'popular';

            // Keep items that pass every active filter.
            // Search combines the visible text plus useful dataset tags.
            const visibleItems = cardData.filter(item => {
                const searchable = (
                    item.brand + ' ' +
                    item.model + ' ' +
                    item.colorway + ' ' +
                    (item.explicitBrand || '') + ' ' +
                    (item.link.dataset.line || '') + ' ' +
                    (item.link.dataset.silhouette || '')
                ).toLowerCase();
                const matchesSearch = !query || searchable.includes(query);

                // Color match is simple substring logic.
                const colorText = item.colorway.toLowerCase();
                const matchesColor = selectedColor === 'all' || colorText.includes(selectedColor);

                // Use explicit gender if provided, otherwise fall back to our guess.
                const effectiveGender = item.explicitGender || item.inferredGender;
                const matchesGender = selectedGender === 'all' || effectiveGender === selectedGender;

                // Same idea for brand: explicit data-* first, then card text.
                const effectiveBrand = normalizeValue(item.explicitBrand || item.brand);
                const matchesBrand = selectedBrand === 'all' || effectiveBrand === selectedBrand;

                // If we don't know sizes for an item yet, we don't block it out.
                const hasSizeData = item.sizes.length > 0;
                const matchesSize = selectedSize === 'all' || !hasSizeData || item.sizes.includes(selectedSize);

                return matchesSearch && matchesColor && matchesGender && matchesBrand && matchesSize;
            });

            // Sort after filtering so order changes only affect visible cards.
            const sortedItems = [...visibleItems];
            if (selectedSort === 'low') {
                // Cheapest first.
                sortedItems.sort((a, b) => a.price - b.price);
            } else if (selectedSort === 'high') {
                // Most expensive first.
                sortedItems.sort((a, b) => b.price - a.price);
            } else if (selectedSort === 'newest') {
                // Newest = most recently added listing in the page data.
                sortedItems.sort((a, b) => b.originalIndex - a.originalIndex);
            } else {
                // Default back to page's original card order.
                sortedItems.sort((a, b) => a.originalIndex - b.originalIndex);
            }

            // Hide everything first, then re-append only what should be shown.
            cardData.forEach(item => {
                item.link.style.display = 'none';
            });

            sortedItems.forEach(item => {
                item.link.style.display = '';
                // Re-append in sorted order so visual order updates immediately.
                productsGrid.appendChild(item.link);
            });

            renderNoResultsMessage(sortedItems.length === 0, query);
        }

        function renderNoResultsMessage(show, query) {
            // Build the empty-state element on first need and reuse it after
            // that. Kept inside .products-grid so the filter sidebar stays
            // put and the message spans the full card area.
            let empty = document.getElementById('no-results-message');
            if (!empty) {
                empty = document.createElement('div');
                empty.id = 'no-results-message';
                empty.className = 'no-results-message';
                empty.innerHTML = `
                    <div class="no-results-icon" aria-hidden="true">🔍</div>
                    <h3 class="no-results-title">No sneakers found</h3>
                    <p class="no-results-sub"></p>
                    <button type="button" class="no-results-reset">Reset filters</button>
                `;
                productsGrid.appendChild(empty);
                empty.querySelector('.no-results-reset')
                    .addEventListener('click', () => resetFiltersToDefault());
            }

            if (!show) {
                empty.style.display = 'none';
                return;
            }

            const sub = empty.querySelector('.no-results-sub');
            sub.textContent = query
                ? `We couldn't find anything matching “${query}”. Try a different keyword or clear your filters.`
                : `Nothing matches the current filter combination. Try widening your selection.`;
            empty.style.display = '';
            // Ensure the message sits at the end of the grid even after the
            // real cards were re-appended above.
            productsGrid.appendChild(empty);
        }

        // Listen for both typing and dropdown changes.
        [searchInput, sizeFilter, colorFilter, genderFilter, brandFilter, sortDropdown]
            .filter(Boolean)
            .forEach(control => {
                control.addEventListener('input', filterAndSortCards);
                control.addEventListener('change', filterAndSortCards);
            });

        function resetFiltersToDefault() {
            // Clear keyword search back to blank.
            if (searchInput) searchInput.value = '';
            // Put each dropdown back to the same defaults used on first page load.
            if (sizeFilter) sizeFilter.value = 'all';
            if (colorFilter) colorFilter.value = 'all';
            if (genderFilter) genderFilter.value = 'all';
            if (brandFilter) brandFilter.value = 'all';
            if (sortDropdown) sortDropdown.value = 'popular';

            // Re-run filter logic so the full default product view is shown immediately.
            filterAndSortCards();
        }

        if (resetFiltersBtn) {
            // One click reset for the whole filter sidebar.
            resetFiltersBtn.addEventListener('click', resetFiltersToDefault);
        }

        // Prevent stale browser-restored values from leaving the page in an empty filtered state.
        if (sizeFilter) sizeFilter.value = 'all';
        if (colorFilter) colorFilter.value = 'all';
        if (genderFilter) genderFilter.value = 'all';
        if (brandFilter) brandFilter.value = 'all';
        if (sortDropdown) sortDropdown.value = 'popular';

        // Run once immediately, and again after optional listings/history data is loaded.
        Promise.all([hydrateFromListings(), hydrateMonthlyChangeFromHistory()]).finally(filterAndSortCards);
    }

    setupBrowseFilters();
    // Call once on load so listing page controls are live.

    function setupTopNavBasketLink() {
        // Adds a reusable basket button to top nav pages that include #top-nav.
        const topNav = document.getElementById('top-nav');
        if (!topNav) return;

        let basketBtn = document.getElementById('global-basket-btn');
        if (!basketBtn) {
            // If nav button isn't there yet, create it dynamically.
            basketBtn = document.createElement('button');
            basketBtn.type = 'button';
            basketBtn.id = 'global-basket-btn';
            basketBtn.className = 'basket-nav-btn';
            basketBtn.innerHTML = '<span class="basket-icon" aria-hidden="true">🛒</span><span class="basket-text">Basket</span><span class="basket-count" id="global-basket-count">0</span>';

            const logoutBtn = document.getElementById('logout-btn');
            if (logoutBtn) {
                topNav.insertBefore(basketBtn, logoutBtn);
            } else {
                topNav.appendChild(basketBtn);
            }
        }

        function readBasketCount() {
            // Basket is stored in localStorage so it can persist across pages.
            try {
                const raw = localStorage.getItem('basketItems');
                const parsed = raw ? JSON.parse(raw) : [];
                if (!Array.isArray(parsed)) return 0;
                return parsed.reduce((sum, item) => sum + Number(item.quantity || 1), 0);
            } catch (error) {
                return 0;
            }
        }

        function renderBasketCount() {
            // Hide the badge when count is 0 to keep the nav cleaner.
            const count = readBasketCount();
            const countEl = document.getElementById('global-basket-count');
            if (!countEl) return;

            countEl.textContent = String(count);
            countEl.style.display = count > 0 ? 'inline-flex' : 'none';
        }

        basketBtn.addEventListener('click', () => {
            // Quick jump to basket page.
            window.location.href = 'basket.html';
        });

        // Update count if basket is changed in another tab/window.
        window.addEventListener('storage', event => {
            if (event.key === 'basketItems') renderBasketCount();
        });

        // Initial paint of badge value.
        renderBasketCount();
    }

    setupTopNavBasketLink();
    // Safe to call on pages with top nav; function exits quietly otherwise.

    function setupTopNavSellButton() {
        // Wire every Sell button on the page: the top-nav one
        // (#sell-btn) plus the action-row one (.sell-btn) that sits next
        // to Buy / Add to Basket. Both forward the sneaker's metadata as
        // query params so the listing form can auto-select the sneaker.
        const sellButtons = [
            document.getElementById('sell-btn'),
            ...document.querySelectorAll('.sell-btn'),
        ].filter(Boolean);
        if (!sellButtons.length) return;

        const buildTarget = () => {
            const nameEl = document.querySelector('.product-header h1')
                || document.querySelector('#product-detail h1');
            const brandEl = document.querySelector('.brand-label');
            const colorEl = document.querySelector('.colorway-label');

            const params = new URLSearchParams();
            if (nameEl)  params.set('name',      nameEl.textContent.trim());
            if (brandEl) params.set('brand',     brandEl.textContent.trim());
            if (colorEl) params.set('colourway', colorEl.textContent.trim());
            const query = params.toString();
            return 'add-new-listing.html' + (query ? ('?' + query) : '');
        };

        const onSellClick = (event) => {
            event.preventDefault();
            const target = buildTarget();
            const role = localStorage.getItem('userRole');
            if (role === 'seller') {
                window.location.href = target;
            } else {
                // If not logged in as a seller, bounce to seller login —
                // carry the target through so the user lands on the
                // prefilled listing form after they authenticate.
                const loginQuery = new URLSearchParams({ role: 'seller', next: target }).toString();
                window.location.href = 'login.html?' + loginQuery;
            }
        };

        // Dedupe in case the same element matches both selectors.
        new Set(sellButtons).forEach(btn => btn.addEventListener('click', onSellClick));
    }

    setupTopNavSellButton();
    // Applies to detail pages and any page that renders the shared top nav.

    function getStoredSellerMessages() {
        // Defensive parse: always return an array, even if storage is broken.
        try {
            const raw = localStorage.getItem('sellerMessages');
            const parsed = raw ? JSON.parse(raw) : [];
            return Array.isArray(parsed) ? parsed : [];
        } catch (error) {
            return [];
        }
    }

    function saveStoredSellerMessages(messages) {
        // Single place to write seller messages to localStorage.
        localStorage.setItem('sellerMessages', JSON.stringify(messages));
    }

    function setupSellerMessagingButtons() {
        // Adds message/review actions under each seller card (except the verified note row).
        const sellerCards = document.querySelectorAll('.seller-item:not(.verified-note)');
        if (!sellerCards.length) return;

        sellerCards.forEach(card => {
            // Avoid adding duplicate action buttons on re-runs.
            if (card.querySelector('.message-seller-btn')) return;

            const sellerName = card.querySelector('.seller-info h3')?.textContent.trim() || 'Seller';
            // Wrapper so message + review buttons sit neatly together.
            const actionRow = document.createElement('div');
            actionRow.className = 'seller-actions-row';

            const messageBtn = document.createElement('button');
            messageBtn.type = 'button';
            messageBtn.className = 'message-seller-btn';
            messageBtn.textContent = 'Message Seller';

            messageBtn.addEventListener('click', () => {
                const role = localStorage.getItem('userRole');
                if (role !== 'buyer') {
                    // Keep messaging buyer-only for now and redirect to buyer login.
                    alert('Please log in as a buyer to message sellers.');
                    window.location.href = 'login.html?role=buyer';
                    return;
                }

                const buyerName = localStorage.getItem('userName') || 'Buyer';
                const productName = document.querySelector('.product-info-section .product-header h1')?.textContent.trim() || 'Sneaker Listing';
                const typedMessage = prompt('Message to ' + sellerName + ':');

                // Empty message? Just stop silently.
                if (!typedMessage || !typedMessage.trim()) {
                    return;
                }

                const allMessages = getStoredSellerMessages();
                // Save newest message at the top so recent chats are easiest to find.
                const messageRecord = {
                    id: Date.now(),
                    sellerName,
                    buyerName,
                    productName,
                    selectedSize: document.body.dataset.selectedSize || 'Not selected',
                    message: typedMessage.trim(),
                    sentAt: new Date().toISOString()
                };

                allMessages.unshift(messageRecord);
                // Persist immediately so seller inbox page can pick it up.
                saveStoredSellerMessages(allMessages);
                alert('Your message was sent to ' + sellerName + '.');
            });

            actionRow.appendChild(messageBtn);

            const reviewBtn = document.createElement('button');
            reviewBtn.type = 'button';
            reviewBtn.className = 'review-seller-btn';
            reviewBtn.textContent = 'Leave a Review';
            // Opens the modal pre-filled with this seller's name.
            reviewBtn.addEventListener('click', () => openReviewModal(sellerName));
            actionRow.appendChild(reviewBtn);

            // Add the action row at the end of this seller card.
            card.appendChild(actionRow);
        });
    }

    function createReviewModal() {
        // Build the review modal once, then just reopen/reuse it.
        if (document.getElementById('review-modal-overlay')) return;

        const overlay = document.createElement('div');
        // We keep selected rating in data-* so events can read/update it easily.
        overlay.id = 'review-modal-overlay';
        overlay.dataset.selectedRating = '0';
        overlay.innerHTML = `
            <div id="review-modal">
                <h3>Review <span id="review-seller-name"></span></h3>
                <div id="star-rating">
                    <span data-value="1">&#9733;</span>
                    <span data-value="2">&#9733;</span>
                    <span data-value="3">&#9733;</span>
                    <span data-value="4">&#9733;</span>
                    <span data-value="5">&#9733;</span>
                </div>
                <p id="star-label">Select a rating</p>
                <textarea id="review-text" placeholder="Share your experience with this seller..."></textarea>
                <div class="review-modal-actions">
                    <button id="review-cancel-btn">Cancel</button>
                    <button id="review-submit-btn">Submit Review</button>
                </div>
            </div>
        `;
        document.body.appendChild(overlay);

        const stars = overlay.querySelectorAll('#star-rating span');
        const starLabel = overlay.querySelector('#star-label');
        // Index 1..5 maps to friendly label text.
        const labelTexts = ['', 'Poor', 'Fair', 'Good', 'Very Good', 'Excellent'];

        // Star interactions: hover preview + click to lock the chosen rating.
        stars.forEach(star => {
            star.addEventListener('mouseover', () => {
                const val = parseInt(star.dataset.value);
                stars.forEach((s, i) => s.classList.toggle('hover', i < val));
            });
            star.addEventListener('mouseout', () => {
                stars.forEach(s => s.classList.remove('hover'));
            });
            star.addEventListener('click', () => {
                const val = parseInt(star.dataset.value);
                overlay.dataset.selectedRating = val;
                stars.forEach((s, i) => s.classList.toggle('selected', i < val));
                starLabel.textContent = labelTexts[val];
            });
        });

        overlay.querySelector('#review-cancel-btn').addEventListener('click', () => {
            // Just hide modal, don't destroy it.
            overlay.style.display = 'none';
        });

        overlay.querySelector('#review-submit-btn').addEventListener('click', () => {
            const sellerNameText = overlay.querySelector('#review-seller-name').textContent;
            const selectedRating = parseInt(overlay.dataset.selectedRating);
            const comment = overlay.querySelector('#review-text').value.trim();

            if (!selectedRating) {
                alert('Please select a star rating.');
                return;
            }
            if (!comment) {
                alert('Please write a review comment.');
                return;
            }

            const buyerName = localStorage.getItem('userName') || 'Anonymous';
            const productName = document.querySelector('.product-info-section .product-header h1')?.textContent.trim() || 'Unknown Product';

            // Keep reviews in localStorage for this prototype.
            let reviews = [];
            try { reviews = JSON.parse(localStorage.getItem('sellerReviews') || '[]'); } catch (e) { reviews = []; }

            reviews.unshift({
                // Basic review payload for this demo.
                id: Date.now(),
                sellerName: sellerNameText,
                buyerName,
                rating: selectedRating,
                comment,
                productName,
                reviewedAt: new Date().toISOString()
            });
            localStorage.setItem('sellerReviews', JSON.stringify(reviews));

            alert('Your review for ' + sellerNameText + ' has been submitted!');
            overlay.style.display = 'none';
        });

        overlay.addEventListener('click', e => {
            // Click outside modal closes it.
            if (e.target === overlay) overlay.style.display = 'none';
        });
    }

    function openReviewModal(sellerName) {
        // Reset modal state each time so an old review draft doesn't carry over.
        createReviewModal();
        const overlay = document.getElementById('review-modal-overlay');
        overlay.querySelector('#review-seller-name').textContent = sellerName;
        overlay.querySelector('#review-text').value = '';
        overlay.querySelector('#star-label').textContent = 'Select a rating';
        overlay.querySelectorAll('#star-rating span').forEach(s => s.classList.remove('selected', 'hover'));
        overlay.dataset.selectedRating = '0';
        overlay.style.display = 'flex';
        // Show modal after fields are reset.
    }

    setupSellerMessagingButtons();
    // Run once so seller cards get their action buttons.

    function setupCheckoutBuyFlow(getSelectedSize) {
        // Handles Buy Now + Add to Basket with the currently selected size/condition.
        const buyBtn = document.querySelector('.buy-btn');
        // If page has no buy button, this flow isn't needed.
        if (!buyBtn) return;
        // Buttons usually live together in a shared action container.
        const actionButtons = buyBtn.closest('.action-buttons');

        let basketBtn = actionButtons?.querySelector('.basket-btn') || null;
        if (actionButtons && !basketBtn) {
            // Create missing Add to Basket button so UX is consistent.
            basketBtn = document.createElement('button');
            basketBtn.type = 'button';
            basketBtn.className = 'basket-btn';
            basketBtn.textContent = 'Add to Basket';

            const sellBtn = actionButtons.querySelector('.sell-btn');
            if (sellBtn) {
                actionButtons.insertBefore(basketBtn, sellBtn);
            } else {
                actionButtons.appendChild(basketBtn);
            }
        }

        function parseCurrency(text) {
            // Strips currency symbols and safely turns price text into a number.
            const value = Number.parseFloat(String(text || '').replace(/[^0-9.]/g, ''));
            return Number.isFinite(value) ? value : 0;
        }

        function readOrderDraft() {
            // Collect product info straight from the page so checkout has one payload.
            const productName = document.querySelector('.product-info-section .product-header h1')?.textContent.trim() || 'Sneaker Listing';
            const colorway = document.querySelector('.product-info-section .product-header .colorway-label')?.textContent.trim() || '';
            const brand = document.querySelector('.product-info-section .product-header .brand-label')?.textContent.trim() || '';
            const productImage = document.getElementById('product-image')?.getAttribute('src') || '';
            const selectedSellerCard = document.querySelector('.seller-item.selected-seller');
            const selectedSellerName = selectedSellerCard?.querySelector('.seller-name-btn')?.textContent.trim() || '';
            const sourcePage = window.location.pathname.split('/').pop() || 'index.html';
            const shownPrice =
                parseCurrency(selectedSellerCard?.querySelector('.seller-price strong')?.textContent) ||
                parseCurrency(document.querySelector('.lowest-ask-price')?.textContent) ||
                parseCurrency(document.querySelector('.price-value')?.textContent) ||
                parseCurrency(document.querySelector('.seller-price strong')?.textContent);

            return {
                productName,
                colorway,
                brand,
                sellerName: selectedSellerName,
                size: getSelectedSize() || '',
                inventorySize: getSelectedSize() || '',
                condition: document.body.dataset.selectedCondition || 'New',
                image: productImage,
                price: shownPrice,
                shipping: 5,
                quantity: 1,
                sourcePage,
                createdAt: new Date().toISOString()
            };
        }

        function getStoredBasketItems() {
            // Read current basket from storage in a safe way.
            try {
                const raw = localStorage.getItem('basketItems');
                const parsed = raw ? JSON.parse(raw) : [];
                return Array.isArray(parsed) ? parsed : [];
            } catch (error) {
                return [];
            }
        }

        function saveStoredBasketItems(items) {
            // Save full basket array back to storage.
            localStorage.setItem('basketItems', JSON.stringify(items));
        }

        function addCurrentItemToBasket() {
            const selectedSize = getSelectedSize();
            if (!selectedSize) {
                alert('Please select a size before adding to basket.');
                return;
            }

            const draft = readOrderDraft();
            if (!draft.sellerName) {
                alert('Please select a seller before adding to basket.');
                return;
            }
            const basketItems = getStoredBasketItems();
            // Match by product + size + condition to avoid duplicate lines.
            const matchKey = (draft.productName + '|' + draft.size + '|' + draft.condition + '|' + draft.sellerName).toLowerCase();
            const existingItem = basketItems.find(item => {
                const existingKey = (item.productName + '|' + item.size + '|' + item.condition + '|' + (item.sellerName || '')).toLowerCase();
                return existingKey === matchKey;
            });

            // If same product/size/condition already exists, just bump quantity.
            if (existingItem) {
                existingItem.quantity = Number(existingItem.quantity || 1) + 1;
                existingItem.updatedAt = new Date().toISOString();
            } else {
                basketItems.push({
                    id: Date.now(),
                    ...draft,
                    quantity: 1
                });
            }

            saveStoredBasketItems(basketItems);
            // After adding, take user straight to basket page.
            window.location.href = 'basket.html';
        }

        function refreshBuyState() {
            // Prevent accidental checkout/basket actions when size or seller is missing.
            const hasSize = Boolean(getSelectedSize());
            const sellerCards = document.querySelectorAll('.seller-item:not(.verified-note)');
            const hasSellerChoice = !sellerCards.length || Boolean(document.body.dataset.selectedSeller);
            const canBuy = hasSize && hasSellerChoice;

            buyBtn.disabled = !canBuy;
            buyBtn.title = !hasSize
                ? 'Select a size first'
                : (hasSellerChoice ? '' : 'Select a seller first');
            if (basketBtn) {
                basketBtn.disabled = !canBuy;
                basketBtn.title = !hasSize
                    ? 'Select a size first'
                    : (hasSellerChoice ? '' : 'Select a seller first');
            }
        }

        buyBtn.addEventListener('click', () => {
            const selectedSize = getSelectedSize();
            if (!selectedSize) {
                alert('Please select a size before continuing to checkout.');
                return;
            }

            const draft = readOrderDraft();
            if (!draft.sellerName) {
                alert('Please select a seller before continuing to checkout.');
                return;
            }
            // Checkout page reads this draft to pre-fill order summary.
            localStorage.setItem('checkoutOrderDraft', JSON.stringify(draft));
            window.location.href = 'checkout.html';
        });

        if (basketBtn) {
            basketBtn.addEventListener('click', addCurrentItemToBasket);
        }

        // Run once on load, then again whenever size selection changes.
        refreshBuyState();
        window.addEventListener('pp:sizeChange', refreshBuyState);
        window.addEventListener('pp:sellerChange', refreshBuyState);
    }

    // If this page has a logout button, send user back to login when clicked
    const logoutBtn = document.getElementById('logout-btn');
    if (logoutBtn) {
        logoutBtn.addEventListener('click', () => {
            // Simple client-side logout route for this project.
            window.location.href = 'login.html';
        });
    }

    // Size filter setup for product detail pages
    let selectedSize = null;
    let selectedSeller = null;
    let sellerInventoryState = null;
    const infoBar = document.querySelector('.sellers-info-bar');

    function getAllSizeButtons() {
        // Query fresh each time because seller inventory updates can rebuild these buttons.
        return document.querySelectorAll('.size-btn, .size-option-btn');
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

    function getCurrentPageKey() {
        return window.location.pathname.split('/').pop() || 'index.html';
    }

    function getSellerCardName(card) {
        return card.querySelector('.seller-name-btn, .seller-info h3')?.textContent.trim() || '';
    }

    function parseItemsCount(text) {
        const value = Number.parseInt(String(text || '').replace(/[^0-9]/g, ''), 10);
        return Number.isFinite(value) ? value : 0;
    }

    function buildInitialSellerInventoryState() {
        const state = {};
        document.querySelectorAll('.seller-item:not(.verified-note)').forEach(card => {
            const sellerName = getSellerCardName(card);
            if (!sellerName) return;

            const itemsCount = parseItemsCount(card.querySelector('.items-count')?.textContent);
            const sizes = [...card.querySelectorAll('.seller-sizes-box .size-btn')]
                .map(button => button.textContent.trim())
                .filter(Boolean);

            state[sellerName] = {
                itemsCount,
                sizes
            };
        });
        return state;
    }

    function loadSellerInventoryState() {
        const allPages = getSellerInventoryStorage();
        const pageKey = getCurrentPageKey();
        if (!allPages[pageKey]) {
            allPages[pageKey] = buildInitialSellerInventoryState();
            saveSellerInventoryStorage(allPages);
        }

        sellerInventoryState = allPages[pageKey] || {};
        return sellerInventoryState;
    }

    function applySellerInventoryState() {
        if (!sellerInventoryState) return;

        document.querySelectorAll('.seller-item:not(.verified-note)').forEach(card => {
            const sellerName = getSellerCardName(card);
            if (!sellerName) return;

            const sellerState = sellerInventoryState[sellerName];
            if (!sellerState) return;

            const itemsCountEl = card.querySelector('.items-count');
            const sizesBox = card.querySelector('.seller-sizes-box');
            const sizeLabel = sizesBox?.querySelector('.size-label');
            const sizes = Array.isArray(sellerState.sizes) ? sellerState.sizes.filter(Boolean) : [];
            let itemsCount = Number(sellerState.itemsCount || 0);

            if (!sizes.length) {
                itemsCount = 0;
            } else if (itemsCount < sizes.length) {
                itemsCount = sizes.length;
            }

            sellerState.itemsCount = itemsCount;

            if (itemsCountEl) {
                itemsCountEl.textContent = itemsCount === 1
                    ? '1 item in stock'
                    : itemsCount + ' items in stock';
            }

            if (sizesBox) {
                [...sizesBox.querySelectorAll('.size-btn')].forEach(button => button.remove());
                sizes.forEach(size => {
                    const sizeButton = document.createElement('button');
                    sizeButton.type = 'button';
                    sizeButton.className = 'size-btn';
                    sizeButton.textContent = size;
                    sizesBox.appendChild(sizeButton);
                });

                if (sizeLabel) {
                    sizesBox.insertBefore(sizeLabel, sizesBox.firstChild);
                }
            }

            card.style.display = sizes.length && itemsCount > 0 ? '' : 'none';
        });
    }

    function updateInfoBarText() {
        if (!infoBar) return;

        if (selectedSize && selectedSeller) {
            infoBar.textContent = 'Selected size: ' + selectedSize + ' | Selected seller: ' + selectedSeller;
            return;
        }

        if (selectedSize) {
            infoBar.textContent = 'Selected size: ' + selectedSize;
            return;
        }

        if (selectedSeller) {
            infoBar.textContent = 'Selected seller: ' + selectedSeller;
            return;
        }

        infoBar.textContent = 'Select a size below to see which sellers have it in stock';
    }

    function clearSellerSelection() {
        selectedSeller = null;
        document.body.dataset.selectedSeller = '';
        document.querySelectorAll('.seller-item').forEach(seller => {
            seller.classList.remove('selected-seller');
            seller.querySelector('.seller-name-btn')?.classList.remove('selected');
        });
        updateInfoBarText();
        window.dispatchEvent(new Event('pp:sellerChange'));
    }

    function selectSellerCard(card) {
        const sellerButton = card.querySelector('.seller-name-btn');
        const sellerName = sellerButton?.textContent.trim() || '';
        if (!sellerName) return;

        document.querySelectorAll('.seller-item').forEach(seller => {
            seller.classList.remove('selected-seller');
            seller.querySelector('.seller-name-btn')?.classList.remove('selected');
        });

        card.classList.add('selected-seller');
        sellerButton.classList.add('selected');
        selectedSeller = sellerName;
        document.body.dataset.selectedSeller = sellerName;
        updateInfoBarText();
        window.dispatchEvent(new Event('pp:sellerChange'));
    }

    function setupSellerSelection() {
        const sellerCards = document.querySelectorAll('.seller-item:not(.verified-note)');
        if (!sellerCards.length) return;

        sellerCards.forEach(card => {
            const sellerHeading = card.querySelector('.seller-info h3');
            if (!sellerHeading || card.querySelector('.seller-name-btn')) return;

            const sellerName = sellerHeading.textContent.trim();
            const sellerButton = document.createElement('button');
            sellerButton.type = 'button';
            sellerButton.className = 'seller-name-btn';
            sellerButton.textContent = sellerName;
            sellerButton.setAttribute('aria-label', 'Select seller ' + sellerName);

            sellerButton.addEventListener('click', () => {
                if (selectedSeller === sellerName) {
                    clearSellerSelection();
                    return;
                }
                selectSellerCard(card);
            });

            sellerHeading.replaceWith(sellerButton);
        });

        if (document.body.dataset.selectedSeller) {
            const existingCard = [...sellerCards].find(card => {
                return card.querySelector('.seller-name-btn')?.textContent.trim() === document.body.dataset.selectedSeller;
            });
            if (existingCard) {
                selectSellerCard(existingCard);
            }
        }
    }

    // Default text before any size is picked
    if (infoBar) {
        infoBar.textContent = 'Select a size below to see which sellers have it in stock';
    }

    loadSellerInventoryState();
    applySellerInventoryState();

    // Main helper: apply selected size to buttons + seller list
    function selectSize(size) {
        // Store currently selected size in memory + body dataset.
        selectedSize = size;
        document.body.dataset.selectedSize = size;
        // Broadcast a custom event so other modules (buy/basket) can react.
        window.dispatchEvent(new Event('pp:sizeChange'));

        // Highlight matching size button
        getAllSizeButtons().forEach(btn => {
            btn.classList.toggle('selected', btn.textContent.trim() === size);
        });

        updateInfoBarText();

        // Show only sellers that have this size
        document.querySelectorAll('.seller-item').forEach(seller => {
            if (seller.classList.contains('verified-note')) return;

            const hasSize = [...seller.querySelectorAll('.seller-sizes-box .size-btn')]
                .some(b => b.textContent.trim() === size);
            // Only keep sellers visible if they stock this size.
            seller.style.display = hasSize ? '' : 'none';
        });

        const selectedSellerCard = document.querySelector('.seller-item.selected-seller');
        if (selectedSellerCard && selectedSellerCard.style.display === 'none') {
            clearSellerSelection();
        }
    }

    // Click behavior for size buttons (select or unselect)
    document.addEventListener('click', event => {
        const btn = event.target.closest('.size-btn, .size-option-btn');
        if (!btn) return;

        const size = btn.textContent.trim();

        if (size === selectedSize) {
            // Clicking same size again resets the filter.
            selectedSize = null;
            document.body.dataset.selectedSize = '';
            // Notify listeners that size is now cleared.
            window.dispatchEvent(new Event('pp:sizeChange'));
            getAllSizeButtons().forEach(button => button.classList.remove('selected'));
            // Show all sellers again after clearing size filter.
            document.querySelectorAll('.seller-item').forEach(s => s.style.display = '');
            updateInfoBarText();
            return;
        }

        selectSize(size);
    });

    // If a size was already stored, apply it when page loads
    if (document.body.dataset.selectedSize) {
        selectSize(document.body.dataset.selectedSize);
    }

    setupSellerSelection();
    updateInfoBarText();

    setupCheckoutBuyFlow(() => selectedSize || document.body.dataset.selectedSize || '');
    // Pass a getter so checkout flow always sees the latest selected size.

    // Condition buttons: adjust shown price based on shoe condition
    const conditionBtns = document.querySelectorAll('.condition-btn');
    const priceEl = document.querySelector('.price-value');

    if (conditionBtns.length && priceEl) {
        // Read initial visible price as the baseline for condition multipliers.
        const basePrice = parseFloat(priceEl.textContent.replace(/[^0-9.]/g, ''));

        // Multipliers for each condition option
        function getMultiplier(condition) {
            const c = condition.trim().toLowerCase();
            if (c === 'new') return 1.0;
            if (c.includes('defect')) return 0.9;
            if (c.includes('lightly used')) return 0.85;
            if (c === 'used') return 0.75;
            return 1.0;
        }

        // Update selected state and price text on screen
        function updatePrice(btn) {
            const label = btn.querySelector('span')?.textContent || btn.textContent;
            // New displayed price = base price x condition multiplier.
            const newPrice = Math.round(basePrice * getMultiplier(label));

            conditionBtns.forEach(b => b.classList.remove('selected'));
            btn.classList.add('selected');
            priceEl.textContent = '£' + newPrice;
            // Save selected condition for basket/checkout draft.
            document.body.dataset.selectedCondition = label.trim();
        }

        // Attach click handlers to every condition button
        conditionBtns.forEach(btn => {
            btn.addEventListener('click', () => updatePrice(btn));
        });

        // Keep currently selected condition in sync on load
        const activeBtn = [...conditionBtns].find(b => b.classList.contains('selected'));
        if (activeBtn) updatePrice(activeBtn);
    }

    // ── 30-Day Prediction buttons ──────────────────────────────────────────
    // Retail price lookup so the model gets a sensible input (it needs the
    // original retail, not the current resale ask).
    const retailPriceLookup = {
        'jordan 1 retro high':             170,
        'yeezy boost 350 v2':              220,
        'dunk low':                        110,
        'travis scott x air jordan 1 low': 150,
        'new balance 550':                 110,
        'air jordan 4 retro':              210,
        'air force 1 low':                  90,
        'air max 90':                      130,
        'ultraboost 1.0':                  190,
        'jordan 1 mid':                    115,
        'chuck 70 high':                    85,
        'air jordan 3 retro':              200,
        '574 core':                         85,
        'dunk high':                       110,
        'yeezy slide':                      60,
        'air max 97':                      175,
        'forum low':                        90,
        'air jordan 11 retro':             220,
        'air jordan 5 retro':              210,
        'air max 1':                       130,
        'blazer mid 77':                    95,
        'yeezy boost 700':                 300,
        'chuck taylor all star':            60,
    };

    // On the homepage, prefetch the 30-day predicted price for every card
    // and render it inline beneath the "30-Day Prediction" button so the
    // figure is visible at a glance without needing to click.
    async function prefetchCardPredictions() {
        const cards = document.querySelectorAll('.product-card');
        cards.forEach(async card => {
            const btn = card.querySelector('.prediction-btn');
            if (!btn) return;
            // Strip any pre-baked "£XXX %" suffix from the button label.
            btn.textContent = '30-Day Prediction';
            const sneakerName = card.querySelector('h4')?.textContent.trim() || '';
            const brand = card.querySelector('.brand')?.textContent.trim() || 'Nike';
            const retail = retailPriceLookup[sneakerName.toLowerCase()] || 100;
            if (!sneakerName) return;

            // Inject (or re-use) a paragraph below the button.
            let out = card.querySelector('.card-predicted-price');
            if (!out) {
                out = document.createElement('p');
                out.className = 'card-predicted-price';
                out.textContent = 'Predicted: …';
                btn.insertAdjacentElement('afterend', out);
            }

            try {
                const response = await fetch('http://127.0.0.1:5000/predict', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        brand, sneaker_name: sneakerName,
                        retail_price: retail, shoe_size: 10,
                        buyer_region: 'California', days_ahead: 30,
                    }),
                    signal: AbortSignal.timeout(5000),
                });
                if (!response.ok) throw new Error('api');
                const data = await response.json();
                out.textContent = 'Predicted: £' + Number(data.predicted_price).toFixed(2);
            } catch (_) {
                out.textContent = 'Predicted: unavailable';
            }

            // Update the 12-month range + average from real historical data.
            try {
                const url = 'http://127.0.0.1:5000/stats?sneaker_name='
                    + encodeURIComponent(sneakerName);
                const r = await fetch(url, { signal: AbortSignal.timeout(5000) });
                if (!r.ok) return;
                const stats = await r.json();
                const rangeEl = card.querySelector('.range-row .range');
                const avgEl = card.querySelector('.range-row .avg');
                // Show first-month → last-month so the range matches the
                // direction of the historical chart on the detail page.
                if (rangeEl) rangeEl.textContent =
                    '£' + Math.round(stats.first) + ' → £' + Math.round(stats.last);
                if (avgEl) avgEl.textContent =
                    'Avg: £' + Math.round(stats.avg);
            } catch (_) { /* keep hardcoded fallback on failure */ }
        });
    }

    function setupPredictionButtons() {
        const predBtns = document.querySelectorAll('.prediction-btn');
        if (!predBtns.length) return;

        // Create a small overlay modal to show the result
        const modal = document.createElement('div');
        modal.id = 'prediction-modal';
        modal.innerHTML = `
            <div id="prediction-modal-box">
                <h3>30-Day Price Prediction</h3>
                <p id="prediction-modal-sneaker"></p>
                <p id="prediction-modal-price"></p>
                <p id="prediction-modal-note">Powered by Random Forest ML model</p>
                <button id="prediction-modal-close">Close</button>
            </div>
        `;
        modal.style.cssText = `
            display:none; position:fixed; inset:0; background:rgba(0,0,0,0.55);
            z-index:9999; align-items:center; justify-content:center;
        `;
        const box = modal.querySelector('#prediction-modal-box');
        box.style.cssText = `
            background:#fff; padding:28px 32px; border-radius:12px;
            max-width:340px; width:90%; text-align:center; box-shadow:0 8px 32px rgba(0,0,0,0.25);
        `;
        modal.querySelector('#prediction-modal-price').style.cssText =
            'font-size:2rem; font-weight:700; color:#c0392b; margin:12px 0;';
        modal.querySelector('#prediction-modal-note').style.cssText =
            'font-size:0.75rem; color:#888; margin-bottom:16px;';
        modal.querySelector('#prediction-modal-close').style.cssText =
            'padding:8px 24px; background:#c0392b; color:#fff; border:none; border-radius:6px; cursor:pointer;';

        document.body.appendChild(modal);

        modal.querySelector('#prediction-modal-close').addEventListener('click', () => {
            modal.style.display = 'none';
        });
        modal.addEventListener('click', e => {
            if (e.target === modal) modal.style.display = 'none';
        });

        predBtns.forEach(btn => {
            btn.addEventListener('click', async (e) => {
                // Stop the parent <a> link from navigating while we do the fetch
                e.preventDefault();
                e.stopPropagation();

                const card = btn.closest('.product-card');
                if (!card) return;

                const brand       = card.querySelector('.brand')?.textContent.trim() || 'Nike';
                const sneakerName = card.querySelector('h4')?.textContent.trim() || '';
                const retailPrice = retailPriceLookup[sneakerName.toLowerCase()] || 100;
                const shoeSize    = parseFloat(
                    document.getElementById('size-filter')?.value || '9'
                ) || 9;

                // Show a loading state so it's obvious something is happening
                const originalText = btn.textContent;
                btn.textContent = 'Loading…';
                btn.disabled = true;

                try {
                    const response = await fetch('http://127.0.0.1:5000/predict', {
                        method:  'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({
                            brand,
                            sneaker_name:  sneakerName,
                            retail_price:  retailPrice,
                            shoe_size:     shoeSize,
                            buyer_region:  'California',
                            days_ahead:    30
                        }),
                        // 5-second timeout – fall back gracefully if server isn't running
                        signal: AbortSignal.timeout(5000)
                    });

                    if (!response.ok) throw new Error('API error');
                    const data = await response.json();

                    // Show the prediction in a clean modal
                    modal.querySelector('#prediction-modal-sneaker').textContent = sneakerName;
                    modal.querySelector('#prediction-modal-price').textContent =
                        '£' + data.predicted_price.toFixed(2);
                    modal.style.display = 'flex';

                } catch (err) {
                    // If the Python server isn't running, show a friendly notice
                    modal.querySelector('#prediction-modal-sneaker').textContent = sneakerName;
                    modal.querySelector('#prediction-modal-price').textContent = '—';
                    modal.querySelector('#prediction-modal-note').textContent =
                        'Prediction server not running. Start price_api.py to see live predictions.';
                    modal.style.display = 'flex';
                } finally {
                    btn.textContent = originalText;
                    btn.disabled = false;
                }
            });
        });
    }

    setupPredictionButtons();
    prefetchCardPredictions();
    // Hooks up every "30-Day Prediction" button to the Flask ML API.

    function setupDetailPagePrediction() {
        // only run on detail pages that have the price prediction box
        const predBox = document.querySelector('.price-prediction-box');
        if (!predBox) return;

        function addModelExplainerBoxes() {
            const chartSection = document.getElementById('price-history-chart');
            const chartContainer = chartSection?.querySelector('.chart-container');
            if (!chartSection || !chartContainer) return;

            if (chartSection.querySelector('.ml-explainer-wrap')) return;

            const explainer = document.createElement('div');
            explainer.className = 'ml-explainer-wrap';
            explainer.innerHTML = `
                <article class="ml-explainer-box">
                    <h3>How The Estimated Price Is Built</h3>
                    <p>
                        Price Pulse uses a Random Forest regressor for the center estimate. It builds hundreds of decision
                        trees, each tree makes a price prediction, then the model averages those values. That averaging is
                        why the final estimate is usually smoother and more reliable than a single tree.
                    </p>
                </article>
                <article class="ml-explainer-box">
                    <h3>How Columns Are Analysed Before Prediction</h3>
                    <ul class="ml-factor-list">
                        <li>Numeric columns are median-imputed if missing (for example shoe size).</li>
                        <li>Categorical columns are most-frequent imputed if missing.</li>
                        <li>Brand, sneaker name, and buyer region are one-hot encoded.</li>
                        <li>Date columns are split into year/month/day so the model learns seasonality and timing.</li>
                        <li>days_since_release is engineered as max(order_date - release_date, 0).</li>
                    </ul>
                </article>
                <article class="ml-explainer-box">
                    <h3>Why Confidence Is A Range</h3>
                    <p>
                        The center price comes from Random Forest, while low and high bounds are estimated by separate
                        quantile models. The confidence range shows realistic uncertainty, not one exact guaranteed price.
                    </p>
                </article>
            `;

            chartContainer.appendChild(explainer);
        }

        addModelExplainerBoxes();

        // Pull the main product info straight from the detail page.
        // This keeps the page simple because the JS just reads what is already visible.
        const brand       = document.querySelector('.brand-label')?.textContent.trim() || 'Nike';
        const sneakerName = document.querySelector('h1')?.textContent.trim() || '';
        const retailText  = document.querySelector('.detail-item .detail-value')?.textContent.trim() || '100';
        const retailPrice = parseFloat(retailText.replace(/[^0-9.]/g, '')) || 100;

        // These are the bits of the prediction box that change after each API call.
        const priceValueEl  = predBox.querySelector('.price-value');
        const priceLabelEl  = predBox.querySelector('.predicted-price label');
        const statValueEls = predBox.querySelectorAll('.stat-item .stat-value');
        const changeValueEl = statValueEls[0] || null;
        const confidenceValueEl = statValueEls[1] || null;
        // Blank out the hardcoded placeholder figures (e.g. "+1.85%", "HIGH")
        // in the detail-page templates — they're only meaningful once the
        // prediction API returns, and the real numbers render in red below.
        if (changeValueEl) {
            changeValueEl.textContent = '';
            changeValueEl.className = 'stat-value';
        }
        if (confidenceValueEl) {
            confidenceValueEl.textContent = '';
            confidenceValueEl.className = 'stat-value';
        }

        if (!predBox.querySelector('.market-confidence-panel')) {
            const confidencePanel = document.createElement('div');
            confidencePanel.className = 'market-confidence-panel';
            confidencePanel.innerHTML = `
                <div class="market-confidence-header">
                    <div>
                        <p class="market-confidence-kicker">Market Intelligence</p>
                        <h4 class="market-confidence-title">Predicted Price Range (Next 30 Days)</h4>
                        <p class="market-confidence-copy">Based on historical trends and the current model prediction.</p>
                    </div>
                    <div class="market-confidence-tabs" aria-label="Prediction view selector">
                        <button type="button" class="market-confidence-tab active">Predicted</button>
                    </div>
                </div>

                <div class="market-confidence-range-card">
                    <div class="confidence-range-track">
                        <div class="confidence-range-bar"></div>
                        <span class="confidence-range-marker low"></span>
                        <span class="confidence-range-marker target"></span>
                        <span class="confidence-range-marker high"></span>

                        <div class="confidence-range-point low">
                            <strong class="range-value-low">£0</strong>
                            <span>Low</span>
                        </div>
                        <div class="confidence-range-point target">
                            <strong class="range-value-target">£0</strong>
                            <span>Target</span>
                        </div>
                        <div class="confidence-range-point high">
                            <strong class="range-value-high">£0</strong>
                            <span>High</span>
                        </div>
                    </div>
                </div>

                <div class="confidence-range-metrics">
                    <div class="confidence-metric-card">
                        <label>Market Confidence</label>
                        <div class="confidence-meter-row">
                            <div class="confidence-meter">
                                <div class="confidence-meter-fill"></div>
                            </div>
                            <span class="confidence-meter-value">0%</span>
                        </div>
                    </div>
                    <div class="confidence-metric-card">
                        <label>Avg Days to Sell</label>
                        <div class="days-to-sell-value">12-18</div>
                    </div>
                </div>
            `;

            const shoeCondition = predBox.querySelector('.shoe-condition');
            predBox.insertBefore(confidencePanel, shoeCondition || null);
        }

        const confidencePanelEl = predBox.querySelector('.market-confidence-panel');
        const confidenceTitleEl = confidencePanelEl?.querySelector('.market-confidence-title') || null;
        const lowMarkerEl = confidencePanelEl?.querySelector('.confidence-range-marker.low') || null;
        const targetMarkerEl = confidencePanelEl?.querySelector('.confidence-range-marker.target') || null;
        const highMarkerEl = confidencePanelEl?.querySelector('.confidence-range-marker.high') || null;
        const lowPointEl = confidencePanelEl?.querySelector('.confidence-range-point.low') || null;
        const targetPointEl = confidencePanelEl?.querySelector('.confidence-range-point.target') || null;
        const highPointEl = confidencePanelEl?.querySelector('.confidence-range-point.high') || null;
        const lowValueEl = confidencePanelEl?.querySelector('.range-value-low') || null;
        const targetValueEl = confidencePanelEl?.querySelector('.range-value-target') || null;
        const highValueEl = confidencePanelEl?.querySelector('.range-value-high') || null;
        const confidenceMeterFillEl = confidencePanelEl?.querySelector('.confidence-meter-fill') || null;
        const confidenceMeterValueEl = confidencePanelEl?.querySelector('.confidence-meter-value') || null;
        const daysToSellValueEl = confidencePanelEl?.querySelector('.days-to-sell-value') || null;

        // cycling through time windows with the nav arrows
        const dayOptions = [7, 30, 60, 90];
        let currentDayIndex = 1; // default to 30 days

        // multipliers for each condition - "Used" shoes sell for less
        const conditionMultipliers = {
            'New':           1.00,
            'New (Defects)': 0.90,
            'Lightly Used':  0.85,
            'Used':          0.75
        };

        // the raw API prediction - stored so condition changes don't need a re-fetch
        let basePredictedPrice = null;

        // base confidence band from API (for selected size + horizon)
        let baseConfidenceLow = null;
        let baseConfidenceHigh = null;

        // whether the confidence halo is currently visible on the chart
        let showConfidence = false;

        // Store history data once so we can reuse it for the chart and expected change.
        let baseHistoryLabels = null;
        let baseHistoryPrices = null;
        let changeBaselinePrice = retailPrice;

        // the Chart.js instance so we can destroy and rebuild it on updates
        let priceChart = null;

        // --- chart helpers ---

        // Fallback generator used only when API history is unavailable.
        function seededRand(seed) {
            let s = seed;
            return function () {
                s = (s * 9301 + 49297) % 233280;
                return s / 233280;
            };
        }

        // turn the sneaker name into a numeric seed
        function nameSeed(name) {
            return name.split('').reduce((acc, c) => acc + c.charCodeAt(0), 0);
        }

        // Fallback synthetic history.
        function buildSyntheticHistory(predicted) {
            const rand  = seededRand(nameSeed(sneakerName));
            const prices = [];
            let price = predicted * (0.87 + rand() * 0.07);
            for (let i = 0; i < 12; i++) {
                const drift = (predicted - price) * 0.09;
                const noise = (rand() - 0.45) * predicted * 0.025;
                price = Math.max(retailPrice * 0.9, price + drift + noise);
                prices.push(Math.round(price));
            }
            return prices;
        }

        function buildMonthLabels(count = 12) {
            const labels = [];
            const now    = new Date();
            for (let i = count - 1; i >= 0; i--) {
                const d = new Date(now.getFullYear(), now.getMonth() - i, 1);
                labels.push(d.toLocaleDateString('en-GB', { month: 'short', year: '2-digit' }));
            }
            return labels;
        }

        async function fetchHistoricalSeries() {
            try {
                // Ask the local Flask API for monthly prices for the exact sneaker on this page.
                const response = await fetch('http://127.0.0.1:5000/history', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        brand,
                        sneaker_name: sneakerName
                    }),
                    signal: AbortSignal.timeout(5000)
                });

                if (!response.ok) throw new Error('History API error');
                const data = await response.json();

                // Only keep the series if the API gave us matching labels and prices.
                if (
                    Array.isArray(data.labels) &&
                    Array.isArray(data.prices) &&
                    data.labels.length === data.prices.length &&
                    data.labels.length >= 1
                ) {
                    baseHistoryLabels = data.labels;
                    baseHistoryPrices = data.prices.map(v => Number(v)).filter(v => Number.isFinite(v));
                    if (baseHistoryPrices.length) {
                        changeBaselinePrice = baseHistoryPrices[baseHistoryPrices.length - 1];
                    }
                }
            } catch (err) {
                // If history is missing, the rest of the page still works using fallback values.
                baseHistoryLabels = null;
                baseHistoryPrices = null;
                changeBaselinePrice = retailPrice;
            }
        }

        function computeHistoryTrendForecast(daysAhead) {
            // Basic fallback: extend the most recent month-to-month movement forward.
            if (!Array.isArray(baseHistoryPrices) || baseHistoryPrices.length < 2) {
                return retailPrice;
            }
            const last = baseHistoryPrices[baseHistoryPrices.length - 1];
            const prev = baseHistoryPrices[baseHistoryPrices.length - 2];
            const monthlyDelta = last - prev;
            const scaledDelta = monthlyDelta * (daysAhead / 30);
            return Math.max(1, last + scaledDelta);
        }

        function computeHistoryVolatilityPct() {
            // Use monthly returns to build a simple uncertainty range when the API prediction fails.
            if (!Array.isArray(baseHistoryPrices) || baseHistoryPrices.length < 3) {
                return 0.08;
            }

            const returns = [];
            for (let i = 1; i < baseHistoryPrices.length; i++) {
                const prev = baseHistoryPrices[i - 1];
                const curr = baseHistoryPrices[i];
                if (prev > 0) {
                    returns.push((curr - prev) / prev);
                }
            }

            if (!returns.length) return 0.08;
            const mean = returns.reduce((a, b) => a + b, 0) / returns.length;
            const variance = returns.reduce((a, r) => a + Math.pow(r - mean, 2), 0) / returns.length;
            const stdev = Math.sqrt(variance);

            // Keep confidence band practical and readable.
            return Math.min(Math.max(stdev * 2, 0.05), 0.2);
        }

        function formatGbp(value) {
            return '£' + Number(value || 0).toFixed(0);
        }

        function clamp(value, min, max) {
            return Math.min(Math.max(value, min), max);
        }

        function updateConfidencePanel(predicted, confidenceLow, confidenceHigh) {
            if (!confidencePanelEl) return;

            const selectedBtn = predBox.querySelector('.condition-btn.selected');
            const conditionLabel = selectedBtn?.querySelector('span')?.textContent.trim() || 'New';
            const multiplier = conditionMultipliers[conditionLabel] || 1.0;
            const adjustedPredicted = predicted * multiplier;
            const adjustedLow = confidenceLow * multiplier;
            const adjustedHigh = confidenceHigh * multiplier;
            const dayWindow = dayOptions[currentDayIndex] || 30;
            const bandWidthPct = (Math.abs(adjustedHigh - adjustedLow) / Math.max(adjustedPredicted, 1)) * 100;
            const confidenceScore = Math.round(clamp(96 - (bandWidthPct * 2.4) - (dayWindow * 0.16), 58, 92));
            const demandBias = adjustedPredicted >= changeBaselinePrice ? -2 : 2;
            const lowDays = Math.max(6, Math.round((dayWindow / 3) + (bandWidthPct * 0.32) + demandBias));
            const highDays = Math.max(lowDays + 4, Math.round(lowDays + 5 + (bandWidthPct * 0.45)));

            if (confidenceTitleEl) {
                confidenceTitleEl.textContent = `Predicted Price Range (Next ${dayWindow} Days)`;
            }

            const leftPad = 4;
            const rightPad = 96;
            const totalRange = Math.max(adjustedHigh - adjustedLow, 1);
            const targetPct = leftPad + (((adjustedPredicted - adjustedLow) / totalRange) * (rightPad - leftPad));

            [
                [lowMarkerEl, leftPad],
                [targetMarkerEl, clamp(targetPct, leftPad, rightPad)],
                [highMarkerEl, rightPad],
                [lowPointEl, leftPad],
                [targetPointEl, clamp(targetPct, leftPad, rightPad)],
                [highPointEl, rightPad]
            ].forEach(([element, pct]) => {
                if (element) element.style.left = pct + '%';
            });

            if (lowValueEl) lowValueEl.textContent = formatGbp(adjustedLow);
            if (targetValueEl) targetValueEl.textContent = formatGbp(adjustedPredicted);
            if (highValueEl) highValueEl.textContent = formatGbp(adjustedHigh);
            if (confidenceMeterFillEl) confidenceMeterFillEl.style.width = confidenceScore + '%';
            if (confidenceMeterValueEl) confidenceMeterValueEl.textContent = confidenceScore + '%';
            if (daysToSellValueEl) daysToSellValueEl.textContent = lowDays + '-' + highDays;
        }

        // build or rebuild the Chart.js chart with the latest prediction value
        function buildOrUpdateChart(predicted, confidenceLow = null, confidenceHigh = null) {
            const canvas = document.getElementById('priceChart');
            if (!canvas) return;

            const history = (Array.isArray(baseHistoryPrices) && baseHistoryPrices.length >= 2)
                ? baseHistoryPrices.map(v => Math.round(v))
                : buildSyntheticHistory(predicted);
            if (history.length && Number.isFinite(history[history.length - 1])) {
                // Always derive expected-change baseline from the history shown on chart.
                changeBaselinePrice = history[history.length - 1];
            }
            const labels =
                Array.isArray(baseHistoryLabels) &&
                baseHistoryLabels.length === history.length
                    ? baseHistoryLabels
                    : buildMonthLabels(history.length);

            // add one forecast point after historical series
            const predLabel = 'Forecast';
            const allLabels = [...labels, predLabel];

            // predicted dot data - null for all historical months, value at the prediction month
            const predDotData = [...Array(history.length).fill(null), Math.round(predicted)];

            // confidence range comes from the API when available.
            const confLow = Math.round(
                confidenceLow !== null && Number.isFinite(confidenceLow)
                    ? confidenceLow
                    : predicted * 0.98
            );
            const confHigh = Math.round(
                confidenceHigh !== null && Number.isFinite(confidenceHigh)
                    ? confidenceHigh
                    : predicted * 1.02
            );

            // Mix recent momentum with the new prediction so the tooltip trend text feels believable.
            const lastPrice = history[history.length - 1];
            const recentBase = history[Math.max(history.length - 4, 0)] || history[0] || lastPrice;
            const projectedChangePct = ((predicted - lastPrice) / lastPrice) * 100;
            const recentMomentumPct = ((lastPrice - recentBase) / recentBase) * 100;
            const trendScore = (projectedChangePct * 0.75) + (recentMomentumPct * 0.25);

            let trendLabel;
            if      (trendScore > 1.5)  trendLabel = 'Likely to increase in price';
            else if (trendScore < -1.5) trendLabel = 'Likely to decrease in price';
            else                        trendLabel = 'Likely to stay stable';

            // Update the custom legend under the chart every time we rebuild it.
            const legendPred = document.querySelector('.legend-predicted');
            const legendConf = document.querySelector('.legend-confidence');
            if (legendPred) {
                legendPred.querySelectorAll('span')[1].textContent = 'Predicted Price: £' + Math.round(predicted);
                legendPred.style.display = 'inline-flex';
            }
            if (legendConf) {
                legendConf.querySelectorAll('span')[1].textContent = 'Confidence Range (£' + confLow + ' - £' + confHigh + ')';
                legendConf.style.display = showConfidence ? 'inline-flex' : 'none';
            }

            // destroy the old chart before building a new one
            if (priceChart) {
                priceChart.destroy();
                priceChart = null;
            }

            // historical data - null at the prediction month position so there's
            // a visible gap between the history line and the predicted dot
            const histData = [...history, null];

            // the halo dataset only appears when confidence is toggled on -
            // it's a large semi-transparent circle drawn behind the prediction dot
            const haloData = showConfidence ? predDotData : Array(history.length + 1).fill(null);

            priceChart = new Chart(canvas, {
                type: 'line',
                data: {
                    labels: allLabels,
                    datasets: [
                        {
                            // red line showing the last 12 months of sales prices
                            label: 'Historical Price',
                            data: histData,
                            borderColor: '#e3000f',
                            backgroundColor: 'rgba(227,0,15,0.07)',
                            borderWidth: 2,
                            pointRadius: 4,
                            pointBackgroundColor: '#e3000f',
                            tension: 0.3,
                            fill: false,
                            spanGaps: false
                        },
                        {
                            // dashed yellow line connecting the last historical price to the predicted price
                            label: 'Connector',
                            data: [...Array(Math.max(history.length - 1, 0)).fill(null), history[history.length - 1], Math.round(predicted)],
                            borderColor: '#f0c040',
                            borderWidth: 2,
                            borderDash: [5, 5], // dashed pattern: 5px dash, 5px gap
                            pointRadius: 0, // no points on the connector line
                            tension: 0,
                            fill: false,
                            spanGaps: false
                        },
                        {
                            // gold dot at the future prediction month
                            label: 'Predicted',
                            data: predDotData,
                            borderColor: '#f0c040',
                            backgroundColor: '#f0c040',
                            borderWidth: 0,
                            pointRadius: 8,
                            pointHoverRadius: 10,
                            pointBackgroundColor: '#f0c040',
                            tension: 0,
                            fill: false,
                            spanGaps: false
                        },
                        {
                            // large transparent circle shown when confidence is on
                            // visually indicates the uncertainty range around the dot
                            label: 'Confidence Halo',
                            data: haloData,
                            borderColor: 'rgba(240,192,64,0.45)',
                            backgroundColor: 'rgba(240,192,64,0.15)',
                            borderWidth: 1,
                            pointRadius: 20,
                            pointHoverRadius: 20,
                            pointStyle: 'circle',
                            tension: 0,
                            fill: false,
                            spanGaps: false
                        }
                    ]
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    // tooltip shows for the nearest x position so both datasets
                    // appear together in one tooltip panel
                    interaction: { intersect: false, mode: 'index' },
                    plugins: {
                        legend: { display: false }, // we draw our own legend below
                        tooltip: {
                            backgroundColor: '#1a2332',
                            titleColor: '#ffffff',
                            bodyColor: '#cccccc',
                            borderColor: '#333333',
                            borderWidth: 1,
                            padding: 10,
                            callbacks: {
                                label(ctx) {
                                    // show a hint with the trend direction on the predicted dot
                                    if (ctx.dataset.label === 'Predicted' && ctx.raw !== null) {
                                        return [trendLabel, '£' + ctx.raw];
                                    }
                                    // show the price for the historical line
                                    if (ctx.dataset.label === 'Historical Price' && ctx.raw !== null) {
                                        return 'Price: £' + ctx.raw;
                                    }
                                    // hide the halo dataset from the tooltip
                                    return null;
                                }
                            },
                            filter(item) {
                                // filter out null data points and the halo from tooltips
                                return item.raw !== null && item.dataset.label !== 'Confidence Halo' && item.dataset.label !== 'Connector';
                            }
                        }
                    },
                    layout: {
                        padding: {
                            left: 0,
                            right: 0
                        }
                    },
                    scales: {
                        x: {
                            grid:  { color: 'rgba(255,255,255,0.06)' },
                            ticks: { color: '#888', font: { size: 11 } }
                        },
                        y: {
                            grid:  { color: 'rgba(255,255,255,0.06)' },
                            ticks: {
                                color: '#888',
                                font: { size: 11 },
                                // prefix every y-axis label with a pound sign
                                callback: v => '£' + v
                            }
                        }
                    }
                }
            });
        }

        // --- price box helpers ---

        // Adds (or updates) a plain-English sentence under the Confidence
        // range stat so buyers know what the £X – £Y actually means.
        // Injected at runtime so every detail page picks it up without
        // having to edit 25 templates.
        function renderConfidenceExplain(target, low, high) {
            // Remove any legacy standalone box left over from the earlier
            // layout — the explanation now lives inline next to the label.
            const legacy = predBox.querySelector('.prediction-confidence-explain');
            if (legacy) legacy.remove();

            // The Confidence stat-item is the second one in the grid.
            const confItem = predBox.querySelectorAll('.stat-item')[1];
            if (!confItem) return;
            const labelEl = confItem.querySelector('label');
            if (!labelEl) return;

            let el = confItem.querySelector('.prediction-confidence-inline');
            if (!el) {
                el = document.createElement('span');
                el.className = 'prediction-confidence-inline';
                el.style.cssText =
                    'margin-left:10px;color:#cbd5e1;font-size:12px;' +
                    'font-weight:400;line-height:1.4;';
                labelEl.appendChild(el);
            }
            const fmt = (v) => '£' + Number(v).toFixed(2);
            const lo = Number(low), hi = Number(high), t = Number(target);
            if (Number.isFinite(lo) && Number.isFinite(hi) && Number.isFinite(t)) {
                el.textContent =
                    `— Most likely between ${fmt(lo)} and ${fmt(hi)}, ` +
                    `but could be ${fmt(t)} if recent trends continue.`;
            } else {
                el.textContent = '';
            }
        }

        function updateDisplayedPrice() {
            // find which condition button is currently selected
            const selectedBtn    = predBox.querySelector('.condition-btn.selected');
            const conditionLabel = selectedBtn?.querySelector('span')?.textContent.trim() || 'New';
            const multiplier     = conditionMultipliers[conditionLabel] || 1.0;

            // Condition changes the resale value, but it does not require a fresh API call.
            const adjusted = basePredictedPrice * multiplier;
            priceValueEl.textContent = '£' + adjusted.toFixed(2);

            // Compare the adjusted prediction against the most recent historical point on the chart.
            const baseline = Math.max(Number(changeBaselinePrice) || retailPrice || 1, 1);
            const changePercent = ((adjusted - baseline) / baseline * 100).toFixed(2);
            if (changeValueEl) {
                changeValueEl.textContent = (parseFloat(changePercent) >= 0 ? '+' : '') + changePercent + '%';
                changeValueEl.className   = 'stat-value ' + (parseFloat(changePercent) >= 0 ? 'positive' : 'negative');
            }

            if (
                confidenceValueEl &&
                baseConfidenceLow !== null &&
                baseConfidenceHigh !== null
            ) {
                const adjustedLow = baseConfidenceLow * multiplier;
                const adjustedHigh = baseConfidenceHigh * multiplier;
                const bandWidthPct = (Math.abs(adjustedHigh - adjustedLow) / Math.max(adjusted, 1)) * 100;

                confidenceValueEl.textContent =
                    '£' + adjustedLow.toFixed(2) + ' - £' + adjustedHigh.toFixed(2);

                let confidenceClass = 'confidence-medium';
                if (bandWidthPct <= 8) confidenceClass = 'confidence-high';
                else if (bandWidthPct > 16) confidenceClass = 'confidence-low';
                confidenceValueEl.className = 'stat-value ' + confidenceClass;

                renderConfidenceExplain(adjusted, adjustedLow, adjustedHigh);
            }

            if (baseConfidenceLow !== null && baseConfidenceHigh !== null) {
                updateConfidencePanel(basePredictedPrice, baseConfidenceLow, baseConfidenceHigh);
            }
        }

        // fetches a fresh prediction from the API, then updates the price box AND the chart
        async function fetchPrediction(shoeSize, daysAhead) {
            priceValueEl.textContent = 'Loading…';
            if (priceLabelEl) priceLabelEl.textContent = `Predicted Price (${daysAhead} days)`;

            try {
                const response = await fetch('http://127.0.0.1:5000/predict', {
                    method:  'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        brand,
                        sneaker_name: sneakerName,
                        retail_price: retailPrice,
                        shoe_size:    shoeSize,
                        buyer_region: 'California',
                        days_ahead:   daysAhead
                    }),
                    signal: AbortSignal.timeout(5000) // give up after 5 seconds
                });

                if (!response.ok) throw new Error('API error');
                const data = await response.json();

                // store values and refresh both the price box and the chart
                basePredictedPrice = data.predicted_price;
                const parsedLow = Number(data.confidence_low);
                const parsedHigh = Number(data.confidence_high);
                baseConfidenceLow = Number.isFinite(parsedLow)
                    ? parsedLow
                    : data.predicted_price * 0.98;
                baseConfidenceHigh = Number.isFinite(parsedHigh)
                    ? parsedHigh
                    : data.predicted_price * 1.02;
                buildOrUpdateChart(data.predicted_price, baseConfidenceLow, baseConfidenceHigh);
                updateDisplayedPrice();
                renderExplanationPanel(data);
                fetchAndRenderSellers();

            } catch (err) {
                // If the live prediction endpoint fails, fall back to a simple history-based estimate.
                const fallbackPredicted = computeHistoryTrendForecast(daysAhead);
                const volatilityPct = computeHistoryVolatilityPct();

                basePredictedPrice = fallbackPredicted;
                baseConfidenceLow = fallbackPredicted * (1 - volatilityPct);
                baseConfidenceHigh = fallbackPredicted * (1 + volatilityPct);

                if (priceLabelEl) {
                    priceLabelEl.textContent = `Estimated Price (${daysAhead} days, historical)`;
                }
                // Keep the history chart visible even when the API is offline.
                buildOrUpdateChart(fallbackPredicted, baseConfidenceLow, baseConfidenceHigh);
                updateDisplayedPrice();
                renderExplanationPanel(null);
                fetchAndRenderSellers();
            }
        }

        // -----------------------------------------------------------------
        // Fairness indicators injected into the existing seller cards.
        // The detail-page HTML already has .seller-item cards with names,
        // tiers, prices, sizes and buttons. We fetch per-seller pricing
        // from /listings, then for each matching card:
        //   1. Update the displayed price to the DB-seeded value
        //   2. Append a fairness band + retail comparison inside the card
        //   3. Re-sort the cards by fairness (undervalued first)
        //   4. Add a summary line above the list
        // -----------------------------------------------------------------
        const FAIRNESS_SORT = { undervalued: 0, fairly_priced: 1, overpriced: 2, unavailable: 3 };
        const CONDITION_DISPLAY = {
            perfect: 'New', like_new: 'New (Minor Defects)',
            lightly_used: 'Lightly Used', used: 'Used',
        };

        async function fetchAndRenderSellers() {
            console.log('[PP] fetchAndRenderSellers called, sneaker:', sneakerName);
            try {
                const url = 'http://127.0.0.1:5000/listings?sneaker_name='
                    + encodeURIComponent(sneakerName);
                const response = await fetch(url, { signal: AbortSignal.timeout(5000) });
                console.log('[PP] /listings status:', response.status);
                if (!response.ok) return;
                const data = await response.json();
                console.log('[PP] listings count:', data.listings?.length, 'cards:', document.querySelectorAll('.seller-item').length);
                injectFairnessIntoCards(data);
                console.log('[PP] injection done');
            } catch (err) { console.error('[PP] ERROR:', err); }
        }

        function injectFairnessIntoCards(data) {
            const listings = Array.isArray(data.listings) ? data.listings : [];
            if (!listings.length) return;

            // Build a lookup by seller name (lowercase) → listing data.
            // Also aggregate the seller's total quantity across all of
            // their active listings for this sneaker so we can refresh
            // the "X items in stock" line per card from real DB state.
            const byName = {};
            const stockByName = {};
            for (const l of listings) {
                const key = l.seller_name.toLowerCase();
                byName[key] = l;
                const qty = Number(l.quantity != null ? l.quantity : 1) || 0;
                stockByName[key] = (stockByName[key] || 0) + qty;
            }

            // Hide hardcoded seller cards whose seller has no active listing
            // for this sneaker (e.g. they paused / deleted theirs). The
            // /listings endpoint filters by active = 1, so anything missing
            // from `byName` shouldn't appear as an "available seller" here.
            document.querySelectorAll('.seller-item').forEach(card => {
                const nameEl = card.querySelector('.seller-name-btn, .seller-info h3');
                if (!nameEl) return;
                const name = nameEl.textContent.trim().toLowerCase();
                if (!byName[name]) {
                    card.style.display = 'none';
                    card.setAttribute('data-hidden-reason', 'no-active-listing');
                } else {
                    // Reset in case a previous render hid it and the seller
                    // has since resumed their listing.
                    card.style.display = '';
                    card.removeAttribute('data-hidden-reason');
                }
            });

            const cards = document.querySelectorAll('.seller-item');
            const tooltip = 'Fairness is based on the condition-adjusted predicted resale price from the Random Forest model. It is an estimate from historical market data, not a guaranteed market price.';

            for (let i = 0; i < cards.length; i++) {
                const card = cards[i];
                try {
                const nameEl = card.querySelector('.seller-name-btn, .seller-info h3');
                if (!nameEl) continue;
                const name = nameEl.textContent.trim().toLowerCase();
                const l = byName[name];
                if (!l) continue;

                // 1. Update the displayed price from £312 → actual seeded price.
                const priceEl = card.querySelector('.seller-price');
                if (priceEl) {
                    const strongEl = priceEl.querySelector('strong');
                    if (strongEl) strongEl.textContent = '£' + l.listing_price.toFixed(2);
                }

                // Refresh the "X items in stock" line so it tracks the
                // seller's real DB quantity for this sneaker — when the
                // seller bumps quantity in the My Listings edit modal,
                // the next render of this page picks up the new total.
                const stockEl = card.querySelector('.items-count');
                if (stockEl) {
                    const total = stockByName[name] || 0;
                    stockEl.textContent = `${total} item${total === 1 ? '' : 's'} in stock`;
                }

                // Store fairness key on the card for sorting later.
                const f = l.fairness || {};
                const colour = f.colour || 'grey';
                card.dataset.fairnessOrder = FAIRNESS_SORT[f.key] ?? 3;
                card.dataset.listingPrice = l.listing_price;
                card.classList.add('fairness-' + colour);

                // 2. Remove any previous fairness band (in case of re-render).
                const existing = card.querySelector('.fairness-band');
                if (existing) existing.remove();

                // Build the fairness band HTML.
                const pctLabel = (f.percentage_difference !== null
                    && f.percentage_difference !== undefined)
                    ? `${f.percentage_difference > 0 ? '+' : ''}${f.percentage_difference}% vs predicted`
                    : '';
                let retailBadgeHtml = '';
                if (l.retail_badge) {
                    const variant = l.retail_badge.variant === 'below'
                        ? 'retail-badge-below' : 'retail-badge-above';
                    retailBadgeHtml = `<span class="retail-badge ${variant}">${l.retail_badge.label}</span>`;
                }
                const condLabel = CONDITION_DISPLAY[l.condition] || l.condition;

                const band = document.createElement('div');
                band.className = 'fairness-band fairness-band-' + colour;
                band.innerHTML = `
                    <div class="fairness-band-label">
                        <span class="fairness-dot"></span>
                        <strong>${f.label || 'Fairness data unavailable'}</strong>
                        <span class="fairness-info" tabindex="0"
                              data-tooltip="${tooltip}">i</span>
                    </div>
                    <div class="fairness-band-meta">
                        <span>${pctLabel}${pctLabel ? ' · ' : ''}${condLabel}</span>
                        ${retailBadgeHtml}
                    </div>
                    <p class="fairness-explanation">${f.explanation || ''}</p>`;
                card.appendChild(band);
                } catch (_) { }
            }

            // 3. Re-sort cards: undervalued → fairly priced → overpriced.
            const list = document.querySelector('#available-sellers .sellers-list');
            if (list) {
                const sorted = [...list.children].sort((a, b) => {
                    const fa = Number(a.dataset.fairnessOrder ?? 3);
                    const fb = Number(b.dataset.fairnessOrder ?? 3);
                    if (fa !== fb) return fa - fb;
                    return Number(a.dataset.listingPrice || 0) - Number(b.dataset.listingPrice || 0);
                });
                sorted.forEach(el => list.appendChild(el));
            }

            // 4. Summary line above the seller cards.
            const s = data.summary || {};
            const parts = [];
            if (s.undervalued)   parts.push(`${s.undervalued} undervalued`);
            if (s.fairly_priced) parts.push(`${s.fairly_priced} fairly priced`);
            if (s.overpriced)    parts.push(`${s.overpriced} overpriced`);
            const infoBar = document.querySelector('.sellers-info-bar');
            if (infoBar && parts.length) {
                infoBar.textContent = parts.join(', ');
            }
        }

        // -----------------------------------------------------------------
        // Prediction explanation panel (trend paragraph + top factors +
        // plain-English summary). Rendered beneath the price prediction
        // card so users understand why the model predicted what it did.
        // -----------------------------------------------------------------
        const FEATURE_LABELS = {
            sneaker_encoded:      'Sneaker model identity',
            brand_encoded:        'Brand',
            retail_price:         'Original retail price',
            shoe_size_encoded:    'Shoe size',
            days_since_release:   'Time since release',
            sale_month:           'Month of sale',
            sale_year:            'Year of sale',
            buyer_region_encoded: 'Buyer region'
        };

        // Per-factor plain-English explanation used in the factor breakdown.
        const FEATURE_EXPLANATIONS = {
            sneaker_encoded:
                'Which sneaker this is matters most. Some sneakers simply sell for a lot more than others, and the model has learned each one\'s usual price from past sales.',
            brand_encoded:
                'The brand makes a big difference. Some brands are more popular on the resale market than others, so the same kind of shoe can sell for very different amounts depending on the logo.',
            retail_price:
                'The original shop price the sneaker first sold for. More expensive shoes tend to resell for more too.',
            shoe_size_encoded:
                'The size of the shoe. Common adult sizes sell more often and sometimes for higher prices than very small or very large sizes.',
            days_since_release:
                'How old the sneaker is. Prices are usually highest just after a sneaker comes out, then slowly settle down unless it becomes popular again later.',
            sale_month:
                'The time of year. Some months see higher prices than others — for example, prices can rise around the holidays when more people are shopping.',
            sale_year:
                'The year the shoe is being sold in. The resale market has grown over time, so prices in more recent years are generally higher.',
            buyer_region_encoded:
                'Where the buyer is based. The same sneaker can sell for different amounts in different places because demand, shipping costs and local taste vary.'
        };

        // Features whose colour depends on direction of prediction vs avg.
        const DIRECTIONAL_FEATURES = new Set([
            'sneaker_encoded', 'brand_encoded', 'retail_price', 'days_since_release'
        ]);

        function ensureExplanationContainer() {
            let panel = document.getElementById('predictionExplanation');
            if (panel) return panel;
            panel = document.createElement('section');
            panel.id = 'predictionExplanation';
            panel.className = 'prediction-explanation';
            // Insert immediately after the prediction box so it sits directly
            // beneath the predicted price + confidence range.
            predBox.parentNode.insertBefore(panel, predBox.nextSibling);
            return panel;
        }

        function renderExplanationPanel(data) {
            const panel = ensureExplanationContainer();

            // Graceful degrade when the API failed or the payload is partial.
            if (!data
                || typeof data.predicted_price !== 'number'
                || typeof data.average_historical_price !== 'number'
                || !data.trend_explanation
                || !Array.isArray(data.top_three_features)) {
                panel.innerHTML = `
                    <div class="prediction-explanation-fallback">
                        Explanation unavailable for this sneaker.
                    </div>`;
                return;
            }

            const predicted = Number(data.predicted_price);
            const topFeatures = data.top_three_features;

            // Derive the trend direction directly from the chart's own data
            // so the label can never disagree with what the user sees.
            // baseHistoryPrices is the exact array plotted in red on the
            // 12-month chart above; its last value is the last red point
            // that sits immediately before the dashed yellow prediction.
            let ref, refType;
            if (Array.isArray(baseHistoryPrices) && baseHistoryPrices.length) {
                ref = Number(baseHistoryPrices[baseHistoryPrices.length - 1]);
                refType = 'recent';
            } else {
                ref = Number(data.average_historical_price);
                refType = 'average';
            }

            // Classify the move from the last red point to the yellow
            // prediction using a +/-5% dead-band so tiny noise doesn't flip
            // the label. This is the same direction the dashed chart line
            // visually shows.
            const pct = ref > 0 ? ((predicted - ref) / ref) * 100 : 0;
            const absPct = Math.abs(pct).toFixed(1);
            let trend;
            if (pct > 5)       trend = 'rising';
            else if (pct < -5) trend = 'declining';
            else               trend = 'stable';

            const refPhrase = refType === 'recent'
                ? 'what this sneaker has most recently been selling for'
                : 'what this sneaker has usually sold for in the past';
            const refSuffix = refType === 'recent'
                ? '(£' + ref.toFixed(2) + ' most recent monthly average)'
                : '(£' + ref.toFixed(2) + ' on average)';

            // Part 1 — trend paragraph.
            let trendParagraph;
            if (trend === 'rising') {
                trendParagraph = `The predicted price of £${predicted.toFixed(2)} is about ${absPct}% higher than ${refPhrase} ${refSuffix}. That means it is currently in higher demand — more people want it, or fewer pairs are available to buy, so the price is going up.`;
            } else if (trend === 'declining') {
                trendParagraph = `The predicted price of £${predicted.toFixed(2)} is about ${absPct}% lower than ${refPhrase} ${refSuffix}. That means demand has slowed down — either more pairs have become available, or fewer people are trying to buy this model right now.`;
            } else {
                trendParagraph = `The predicted price of £${predicted.toFixed(2)} is close to ${refPhrase} ${refSuffix}. The price has stayed roughly the same, which means the number of buyers and the number of pairs available are in balance — no big spike or drop.`;
            }

            // Part 2 — factor breakdown with colour-coded chips.
            const factorItems = topFeatures.map(f => {
                const key = f.feature_name;
                const label = FEATURE_LABELS[key] || key;
                const explanation = FEATURE_EXPLANATIONS[key]
                    || 'This feature contributed to the prediction.';
                let colourClass;
                if (DIRECTIONAL_FEATURES.has(key)) {
                    colourClass = trend === 'declining' ? 'factor-amber' : 'factor-green';
                } else {
                    colourClass = 'factor-amber';
                }
                return `
                    <li class="factor-item">
                        <span class="factor-dot ${colourClass}" aria-hidden="true"></span>
                        <div class="factor-body">
                            <strong class="factor-label">${label}</strong>
                            <p class="factor-explanation">${explanation}</p>
                        </div>
                    </li>`;
            }).join('');

            // Part 3 — plain-English summary combining trend + top factor.
            const topKey = topFeatures[0]?.feature_name;
            const topLabel = (FEATURE_LABELS[topKey] || 'its main details').toLowerCase();
            let summary;
            if (trend === 'rising') {
                summary = `In short: this sneaker is expected to sell for more than usual, mainly because of its ${topLabel}.`;
            } else if (trend === 'declining') {
                summary = `In short: this sneaker is expected to sell for less than usual, mainly because of its ${topLabel}.`;
            } else {
                summary = `In short: this sneaker is expected to sell for about the usual price, mainly because of its ${topLabel}.`;
            }

            panel.innerHTML = `
                <div class="prediction-explanation-header">
                    <h3>Why this prediction?</h3>
                    <span class="trend-pill trend-${trend}">${trend.charAt(0).toUpperCase() + trend.slice(1)}</span>
                </div>
                <p class="trend-paragraph">${trendParagraph}</p>

                <h4 class="factors-heading">Key factors influencing this prediction</h4>
                <ul class="factors-list">${factorItems}</ul>

                <p class="prediction-summary"><strong>${summary}</strong></p>

                <details class="prediction-disclaimer">
                    <summary>How is this calculated?</summary>
                    <p>This price is worked out by a computer program that has looked at thousands of real past sneaker sales and learned the patterns. It's a best guess based on what has happened before — not a guaranteed price. The actual selling price could be higher or lower.</p>
                </details>
            `;
        }

        // --- wire up interactive controls ---

        // condition buttons - each one adjusts the price without hitting the API again
        const conditionBtns = predBox.querySelectorAll('.condition-btn');
        conditionBtns.forEach(btn => {
            btn.addEventListener('click', () => {
                conditionBtns.forEach(b => b.classList.remove('selected'));
                btn.classList.add('selected');
                if (basePredictedPrice !== null) updateDisplayedPrice();
            });
        });

        // size buttons - clicking a different size re-fetches from the model
        // because the Random Forest uses shoe size as a feature
        const sizeBtns = document.querySelectorAll('.size-option-btn');
        sizeBtns.forEach(btn => {
            btn.addEventListener('click', () => {
                const size = parseFloat(btn.textContent.trim()) || 9;
                fetchPrediction(size, dayOptions[currentDayIndex]);
            });
        });

        // nav arrows cycle through the day windows and re-fetch
        const navArrows = predBox.querySelectorAll('.nav-arrow');
        if (navArrows.length >= 2) {
            navArrows[0].addEventListener('click', () => {
                currentDayIndex = (currentDayIndex - 1 + dayOptions.length) % dayOptions.length;
                const size = parseFloat(document.querySelector('.size-option-btn.selected')?.textContent.trim()) || 9;
                fetchPrediction(size, dayOptions[currentDayIndex]);
            });
            navArrows[1].addEventListener('click', () => {
                currentDayIndex = (currentDayIndex + 1) % dayOptions.length;
                const size = parseFloat(document.querySelector('.size-option-btn.selected')?.textContent.trim()) || 9;
                fetchPrediction(size, dayOptions[currentDayIndex]);
            });
        }

        // confidence range toggle button - shows or hides the halo on the chart
        const confidenceBtn = document.getElementById('confidence-toggle-btn');
        if (confidenceBtn) {
            confidenceBtn.addEventListener('click', () => {
                showConfidence = !showConfidence;
                confidenceBtn.textContent = showConfidence ? 'Hide Confidence Range' : 'Show Confidence Range';
                confidenceBtn.classList.toggle('active', showConfidence);
                // rebuild the chart so the halo dataset is added or removed
                if (basePredictedPrice !== null) {
                    buildOrUpdateChart(basePredictedPrice, baseConfidenceLow, baseConfidenceHigh);
                }
            });
        }

        // Load history first so the chart and expected-change value share the same baseline.
        fetchHistoricalSeries().finally(() => {
            fetchPrediction(9, dayOptions[currentDayIndex]);
        });
    }

    setupLogoHomeButton();
    setupDetailPagePrediction();
    // Wires up the price prediction box and history chart on individual product detail pages.
});
