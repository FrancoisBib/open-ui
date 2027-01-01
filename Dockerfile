FROM nginx:alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY library/by-app /usr/share/nginx/html/library/by-app
COPY design /usr/share/nginx/html/design
COPY index.html /usr/share/nginx/html/index.html
