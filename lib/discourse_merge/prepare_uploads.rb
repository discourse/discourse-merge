# frozen_string_literal: true

require_relative "native_upload_store"
require_relative "prepared_uploads"
require_relative "media_review"

module BulkImport::DiscourseMerge
  class PrepareUploads
    def self.run(configuration, settings_path, progress)
      settings = YAML.safe_load_file(settings_path, symbolize_names: true)
      store = BulkImport::NativeUploadStore.for_preparation(configuration, settings, progress)
      workers = Integer(settings.fetch(:preupload_workers, 20)).clamp(1, 64)
      directory = configuration.directory
      File.open(directory.join("workflow.lock"), "w", 0o600) do |lock|
        unless lock.flock(File::LOCK_EX | File::LOCK_NB)
          raise Error, "Another workflow command is active"
        end
        raise Error, "Use a fresh project after apply" if directory.join("active-run.json").exist?
        if directory.join("mappings.xlsx").exist? || directory.join("setup.lock").exist?
          Workbook.validate!(configuration, progress)
        end
        PreparedUploads.open(PreparedUploads.path_for(configuration), readonly: false) do |state|
          review = MediaReview.new(configuration)
          state.prepare!(configuration, store, progress, workers: workers, review: review)
        end
      end
    end
  end
end
