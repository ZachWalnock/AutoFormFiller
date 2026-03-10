from backend.app.services.parser import generate_parser_artifacts


def main() -> None:
    artifacts = generate_parser_artifacts()
    print(f"schema: {artifacts.schema_path}")
    print(f"overlays: {artifacts.overlay_path}")
    print(f"report: {artifacts.report_path}")
    print(f"preview: {artifacts.preview_pdf_path}")


if __name__ == "__main__":
    main()
