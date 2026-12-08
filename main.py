from azurplan.windows import enable_dpi_awareness

if __name__ == "__main__":
    enable_dpi_awareness()
    from azurplan.app import main
    raise SystemExit(main())
