# frozen_string_literal: true

require_relative "configuration"

module BulkImport::DiscourseMerge
  module CanonicalAccounts
    IDS = [-1, -2].freeze

    def self.capture(connection)
      connection.exec(
        "SELECT id,username FROM users WHERE id IN (#{IDS.join(",")}) ORDER BY id",
      ).to_a
    end

    def self.validate!(source, destination)
      IDS.each do |id|
        incoming = source.find { |row| row.fetch("id").to_i == id }
        retained = destination.find { |row| row.fetch("id").to_i == id }
        raise Error, "Canonical system account missing from source: #{id}" unless incoming
        raise Error, "Canonical system account missing from destination: #{id}" unless retained
        unless incoming.fetch("username") == retained.fetch("username")
          raise Error, "Canonical system account differs: #{id}"
        end
      end
    end
  end
end
