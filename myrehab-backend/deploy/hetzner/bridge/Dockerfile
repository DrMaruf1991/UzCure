FROM nginx:1.28-alpine
RUN apk add --no-cache ca-certificates
COPY nginx.conf /etc/nginx/conf.d/default.conf
EXPOSE 80
