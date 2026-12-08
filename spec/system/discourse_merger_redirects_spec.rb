# frozen_string_literal: true

require_relative "../../lib/discourse_merge/artifacts"
require_relative "../../lib/discourse_merge/redirect_rules"

RSpec.describe "Discourse merge redirects" do
  fab!(:topic)
  fab!(:first_post) { Fabricate(:post, topic:) }
  fab!(:reply) { Fabricate(:post, topic:) }

  it "retains the fragment across the old host and Discourse redirects to a shared reply" do
    SiteSetting.permalink_normalizations =
      BulkImport::DiscourseMerge::RedirectRules.entries("incoming").join("|")
    # Render the native topic HTML so the browser exercises the HTTP redirects directly.
    SiteSetting.crawler_user_agents += "|chrome"
    Fabricate(:permalink, url: "incoming/t/42/3", post: reply)
    anchor = "post_#{reply.post_number}"

    old_origin = "http://old.example.test:#{Capybara.server_port}"
    destination = Discourse.base_url
    old_paths = %w[/t/old-title/42/3?u=alex /p/901/77?u=alex]
    exceptions = { "/p/901/77?u=alex" => "/t/42/3" }
    driver = page.driver
    browser_page_method =
      driver.respond_to?(:with_browser_page) ? :with_browser_page : :with_playwright_page
    driver.public_send(browser_page_method) do |browser|
      browser.route(
        "#{old_origin}/**/*",
        ->(route, request) do
          old_path = URI(request.url).request_uri
          location = "#{destination}/incoming#{exceptions.fetch(old_path, old_path)}"
          route.fulfill(status: 301, headers: { "location" => location }, body: "")
        end,
      )
    end

    old_paths.each do |old_path|
      visit "#{old_origin}#{old_path}##{anchor}"
      expect(page).to have_css("##{anchor}")
      expect(page).to have_current_path(reply.relative_url) { |url| url.fragment == anchor }
    end
  end
end
