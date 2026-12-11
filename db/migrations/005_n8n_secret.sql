-- n8n calls the Studio with HMAC signatures made from STUDIO_SERVICE_TOKEN; N8N_WEBHOOK_SECRET was never used.
update integrations set secret_names = array['STUDIO_SERVICE_TOKEN'] where key = 'n8n';
