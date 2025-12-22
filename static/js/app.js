const { createApp } = Vue

createApp({
    data() {
        return {
            currentView: 'dashboard', // dashboard | settings
            config: {
                directory: '',
                api_key: '',
                model: '',
                min_movie_length: 60,
                limit: 0,
                workers: 3,
                features_dir: ''
            },
            version: '0.0.0',
            saving: false,
            scanStatus: {
                is_scanning: false,
                state: 'Idle',
                processed_files: 0,
                total_files: 0,
                formatted_progress: '0%',
                total_cost: 0.0
            },
            results: [],
            toasts: [],
            applying: false
        }
    },
    computed: {
        allSelected() {
            return this.results.length > 0 && this.results.every(r => r.selected || r.applied);
        },
        selectedCount() {
            return this.results.filter(r => r.selected && !r.applied).length;
        }
    },
    methods: {
        async loadConfig() {
            try {
                const res = await fetch('/api/config');
                const data = await res.json();
                if (data.version) {
                    this.version = data.version;
                    delete data.version;
                }
                this.config = data;
            } catch (e) {
                this.showToast('Failed to load config', 'error');
            }
        },
        async saveConfig() {
            this.saving = true;
            try {
                await fetch('/api/config', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(this.config)
                });
                this.showToast('Configuration saved', 'success');
            } catch (e) {
                this.showToast('Failed to save config', 'error');
            } finally {
                this.saving = false;
            }
        },
        async startScan() {
            try {
                await fetch('/api/scan/start', { method: 'POST' });
                this.scanStatus.is_scanning = true;
                this.showToast('Scan started', 'success');
            } catch (e) {
                this.showToast('Failed to start scan', 'error');
            }
        },
        async stopScan() {
            try {
                await fetch('/api/scan/cancel', { method: 'POST' });
                this.showToast('Stopping scan...', 'warning');
            } catch (e) {
                this.showToast('Failed to stop scan', 'error');
            }
        },
        async applySelected() {
            if (this.selectedCount === 0) return;

            this.applying = true;
            const toApply = this.results
                .filter(r => r.selected && !r.applied)
                .map(r => r.original_path);

            try {
                const res = await fetch('/api/rename/apply', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ files: toApply })
                });
                const data = await res.json();

                // Update local state
                let successCount = 0;
                data.results.forEach(resItem => {
                    const item = this.results.find(r => r.original_path === resItem.original_path);
                    if (item) {
                        if (resItem.success) {
                            item.applied = true;
                            item.selected = false;
                            successCount++;
                        } else {
                            item.error = resItem.error;
                        }
                    }
                });

                this.showToast(`Applied renames to ${successCount} files`, 'success');

            } catch (e) {
                this.showToast('Failed to apply renames', 'error');
            } finally {
                this.applying = false;
            }
        },
        async pollStatus() {
            try {
                const res = await fetch('/api/scan/status');
                const data = await res.json();

                // Update header status
                this.scanStatus = data.status;

                // Merge results (simple approach: replace if different length or just update)
                // We want to preserve 'selected' state if possible.
                // ideally backend returns a unique ID or we use original_path.

                // If list grew, append new items
                if (data.results.length > this.results.length) {
                    // Start from the end of current
                    const newItems = data.results.slice(this.results.length);
                    // Add 'selected' property by default
                    newItems.forEach(item => {
                        item.selected = true; // Auto-select good suggestions?
                        item.applied = false;
                    });
                    this.results.push(...newItems);
                }

                // Also update existing items in case cost/tokens changed or new_filename appeared?
                // Actually usually once results appear they are final for that run unless retried.

            } catch (e) {
                console.error("Polling error", e);
            }
        },
        toggleAll(e) {
            const val = e.target.checked;
            this.results.forEach(r => {
                if (!r.applied) r.selected = val;
            });
        },
        showToast(message, type = 'info') {
            const id = Date.now();
            this.toasts.push({ id, message, type });
            setTimeout(() => {
                this.toasts = this.toasts.filter(t => t.id !== id);
            }, 3000);
        }
    },
    mounted() {
        this.loadConfig();
        // Start polling
        setInterval(this.pollStatus, 1000);
    }
}).mount('#app')
