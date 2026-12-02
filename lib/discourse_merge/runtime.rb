# frozen_string_literal: true

module BulkImport
  module DiscourseMerge
    module Runtime
      PLUGIN_ROOT = File.expand_path("../..", __dir__)
      CORE_ROOT = File.expand_path("../..", PLUGIN_ROOT)

      def self.boot!
        require File.join(CORE_ROOT, "config/environment")
      end
    end
  end
end
