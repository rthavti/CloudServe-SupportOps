# Deployment notes

The service is built for local or proxied use. Before any network exposure:

1. **TLS.** The built-in server speaks plain HTTP. Terminate TLS in a reverse proxy and keep the app on loopback, for example nginx:

   ```
   server {
     listen 443 ssl;
     server_name support-api.example.com;
     ssl_certificate     /etc/ssl/certs/fullchain.pem;
     ssl_certificate_key /etc/ssl/private/privkey.pem;
     location / { proxy_pass http://127.0.0.1:8000; proxy_set_header Host $host; client_max_body_size 1m; }
   }
   ```
2. **Token.** Set `CLOUDSERVE_API_TOKEN` to a long random value (kept in a secret store, not in the repository). Without it the server refuses any non-loopback host.
   `/health` is open by design; everything else needs `Authorization: Bearer <token>`. There is no per-user authorisation and no rate limiting; add both at the proxy if needed.
3. **Audit database.** `/decisions` returns metadata only. The SQLite file holds reply text and retrieved passages, so restrict file access and back it up.
4. **Monitoring.** Counters and histograms are in process memory and **reset to zero on every restart**. Prometheus handles counter resets with `rate()`/`increase()`, but
   totals since an earlier start are lost. `monitoring/prometheus.yml` and the Grafana dashboard are written but have not been run together against this service.
5. **Load.** `python -m scripts.load_test` is a local smoke test (8 clients, 240 requests, 0 errors, p95 about 170 ms). Engine calls are serialised by a lock, so scale out with more
   processes behind the proxy. No sustained-load, failover or availability test has been run.
