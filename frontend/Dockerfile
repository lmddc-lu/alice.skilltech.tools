FROM node:lts-alpine as build

# Set working directory
WORKDIR /app

# Copy package manifests
COPY package*.json ./

# Install dependencies
RUN npm install
RUN npm install -g @angular/cli

# Copy the rest of the application
COPY . .

# Build the application with localization
RUN ng build --configuration=production

# Stage 2: Serve with NGINX
FROM nginx:alpine

# Copy nginx configuration as an envsubst template: the image entrypoint
# renders /etc/nginx/templates/*.template to /etc/nginx/conf.d/*.conf at
# container start, substituting only defined environment variables
# (GLOBAL_PROXY_IP for the real_ip directive; nginx's own $vars are kept).
COPY nginx.conf /etc/nginx/templates/default.conf.template

COPY --from=build /app/dist/frontend/ /usr/share/nginx/html/

# Expose port 80
EXPOSE 80

# Start NGINX
CMD ["nginx", "-g", "daemon off;"]