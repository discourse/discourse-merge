# frozen_string_literal: true

require "discourse_disco_cli"

module DiscourseMergePlugin
  autoload :Command, File.expand_path("command", __dir__)
end

DiscourseDisco::CLI::Registry.register(
  name: "merge",
  command_class: "DiscourseMergePlugin::Command",
  description: "Prepare, review, and merge two Discourse sites",
)
