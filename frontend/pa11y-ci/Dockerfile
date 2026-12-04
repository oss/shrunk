FROM node:24.22.1-alpine@sha256:06d7adf3e0ef61a13f1d28682726366f97a15aa1888c934d3ecec86c33918b53

RUN apk add --no-cache chromium font-liberation

ENV PUPPETEER_SKIP_CHROMIUM_DOWNLOAD=true
ENV PUPPETEER_EXECUTABLE_PATH=/usr/bin/chromium

ENV PA11Y_URL=localhost:3000
ENV PA11Y_THEME=light

COPY package.json package-lock.json /opt/shrunk-pa11y-ci/
RUN cd /opt/shrunk-pa11y-ci && npm ci --omit=dev --ignore-scripts

RUN mkdir workspace
COPY . .
COPY entrypoint.sh /opt/shrunk-pa11y-ci/entrypoint.sh
COPY combine-reports.js /opt/shrunk-pa11y-ci/combine-reports.js
RUN chmod +x /opt/shrunk-pa11y-ci/entrypoint.sh

ENTRYPOINT ["/opt/shrunk-pa11y-ci/entrypoint.sh"]
