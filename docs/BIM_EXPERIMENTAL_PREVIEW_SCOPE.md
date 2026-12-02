# BIM preview: feasible first release

## Status

This repository does not currently contain a Telegram bot, a Telegram Mini App, a developer-mode/experimental-features area, a BIM parser, or a model renderer. Therefore a Telegram Mini App cannot be attached to the existing messenger from this repository alone. Telegram requires a hosted web app and bot configuration; the Mini App must also validate Telegram's signed `initData` on the server.

## Recommended first supported format: IFC

Do not claim support for “all BIM editors” in the first release. Pick IFC as the interchange format for the first model preview. Users of Revit, Archicad, nanoCAD, and other tools can export IFC when their installed edition supports it. Direct support for proprietary native files such as RVT or PLN requires separate vendor SDKs, licensing, and format-specific converters.

The first useful slice should provide:

1. A model upload and preview page, initially hosted with Soyuz and later opened from a Telegram Mini App button.
2. IFC validation, file-size limits, and conversion in an isolated worker.
3. GLB output plus a small metadata manifest (project, storeys, element counts, warnings).
4. A browser 3D viewer for orbit, zoom, fit-to-model, and selection/metadata.
5. Per-user authorization and short-lived access to converted files; delete temporary uploads after conversion or expiry.

IfcOpenShell's `IfcConvert` already converts IFC geometry to GLB and other viewer-friendly formats. That is a safer first geometry path than writing a new IFC geometry engine. Rust can own the upload/job boundary, validation, temporary-file lifecycle, and worker orchestration. Telegram's Mini App surface and 3D viewer still need web technologies; “all Rust” is not a realistic requirement for this feature.

## nanoCAD integration

nanoCAD documents APIs for .NET, C++, COM, LISP and scripting; Python can automate nanoCAD through COM on Windows. This is useful for a Windows-side exporter/add-in, but it requires nanoCAD installed and its matching SDK/API. It does not provide a general server-side Python package that reads every CAD/BIM format. A small nanoCAD adapter could export a drawing/model to IFC, then submit that IFC to the shared preview service.

## Required before Telegram rollout

- Create/configure the Telegram bot and Mini App URL.
- Provide an HTTPS deployment host/domain and configure allowed origins.
- Validate Telegram `initData` server-side; never trust `initDataUnsafe` for authorization.
- Choose initial file limits, retention period, and whether users may share model links.
- Verify the IFC export routes and versions used by the target customer tools.

## References

- [Telegram Mini Apps: launch, setup, and initData validation guidance](https://core.telegram.org/bots/webapps)
- [IfcOpenShell: IFC tooling and IfcConvert outputs, including GLB](https://docs.ifcopenshell.org/ifcconvert.html)
- [nanoCAD API programming interfaces](https://www.de.nanocad.com/learning/online-help/nanocad-platform/software-extensions/)
- [nanoCAD developer information](https://pt.nanocad.com/community/developers/)
