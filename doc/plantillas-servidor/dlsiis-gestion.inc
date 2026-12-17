RewriteEngine On
RewriteCond /run/dlsiis-gestion-mantenimiento -f
RewriteCond %{CONN_REMOTE_ADDR} !^(127\.0\.0\.1|::1)$
RewriteRule ^/gestion(?:/|$) - [R=503,L]

RedirectMatch 308 ^/gestion$ /gestion/
ProxyPass /gestion/static/ !
Alias /gestion/static/ /srv/dlsiis/gestion/staticfiles/
<Directory /srv/dlsiis/gestion/staticfiles/>
    Options -Indexes
    AllowOverride None
    Require all granted
</Directory>
ProxyPreserveHost On
ProxyPass /gestion/ http://127.0.0.1:8001/
ProxyPassReverse /gestion/ http://127.0.0.1:8001/
<Location /gestion/>
    RequestHeader set X-Forwarded-Proto "https"
    RequestHeader set X-Real-IP "expr=%{REMOTE_ADDR}"
</Location>
