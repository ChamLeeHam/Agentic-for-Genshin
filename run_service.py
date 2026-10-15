"""Desktop backend entry point and crash-isolated local accelerator probe."""
import sys

if __name__ == '__main__':
    if len(sys.argv)>1 and sys.argv[1]=='--embedding-probe':
        from genshin_assistant.tools.providers.embedding_probe import main
        main(sys.argv[2:])
    else:
        from genshin_assistant.application.native_service import main
        main()
