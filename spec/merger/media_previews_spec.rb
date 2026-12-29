# frozen_string_literal: true

require_relative "../../lib/discourse_merge/configuration"
require_relative "../../lib/discourse_merge/media_previews"

RSpec.describe BulkImport::DiscourseMerge::MediaPreviews do
  it "renders a bounded JPEG without cropping on Vips-only core" do
    file = Rails.public_path.join("images/default-apple-touch-icon.png")
    allow(GlobalSetting).to receive(:respond_to?).and_call_original
    allow(GlobalSetting).to receive(:respond_to?).with(:enable_vips_image_processing).and_return(
      false,
    )
    jpeg = described_class.thumbnail(file)
    expect(FastImage.type(StringIO.new(jpeg))).to eq(:jpeg)
    expect(FastImage.size(StringIO.new(jpeg))).to eq([110, 110])
  end

  it "omits an unreadable preview without stopping workbook export" do
    Tempfile.create(%w[invalid .png]) do |file|
      file.write("invalid")
      file.flush
      expect(described_class.thumbnail(Pathname(file.path))).to be_nil
    end
  end
end
