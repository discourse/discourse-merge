# frozen_string_literal: true

require_relative "../lib/discourse_merge/cli"

module DiscourseMergePlugin
  class Command < DiscourseDisco::CLI::Command
    # Keep the existing operator flags and exit statuses while porting the workflow.
    def parse(input)
      @arguments = input.shift(input.length)
      self
    end

    def call
      status = BulkImport::DiscourseMerge::CLI.run(@arguments)
      exit(status) unless status.zero?
    end
  end
end
