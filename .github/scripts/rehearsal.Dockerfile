FROM discourse/discourse_dev:release@sha256:1aa765b183d51f93c4d8ce1c5ca1b8a784714eec18e67cecccf39f1f570897b7

RUN gem install bundler -v 4.0.23 --no-document \
 && npm install --global pnpm@12.11.2
