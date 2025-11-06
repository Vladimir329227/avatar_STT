#!/usr/bin/env python3
"""
Скрипт для запуска сравнения микрофонов
"""

import sys
import os

def check_dependencies():
    """Проверяет наличие необходимых зависимостей"""
    try:
        import whisper
        import speech_recognition
        import numpy
        import scipy
        import pyaudio
        print("✅ Все зависимости установлены")
        return True
    except ImportError as e:
        print(f"❌ Отсутствует зависимость: {e}")
        print("Установите зависимости: pip install -r requirements.txt")
        return False

def main():
    """Главная функция"""
    print("🎤 Сравнение качества микрофонов")
    print("=" * 50)
    
    # Проверяем зависимости
    if not check_dependencies():
        sys.exit(1)
    
    # Импортируем и запускаем сравнение
    try:
        from comparison_stt import main as comparison_main
        comparison_main()
    except KeyboardInterrupt:
        print("\n👋 Программа завершена пользователем")
    except Exception as e:
        print(f"❌ Ошибка: {e}")
        sys.exit(1)

if __name__ == "__main__":
    main()

