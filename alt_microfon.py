import socket
import base64
import time
import threading
import wave
import struct
import array

class RTSPAudioRecorder:
    def __init__(self, host, port=554, username="igsound", password="igsound"):
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.rtsp_socket = None
        self.rtp_socket = None
        self.session_id = None
        self.cseq = 1
        self.audio_buffer = bytearray()
        self.recording = False
        
        # Параметры аудио из настроек устройства
        self.sample_rate = 24000  # 24000 Гц
        self.channels = 1  # моно
        self.sample_width = 2  # 16-bit PCM = 2 байта
        self.payload_type = 96  # Из SDP: a=rtpmap:96 L16/24000/1
        
    def get_auth_header(self):
        """Генерация заголовка авторизации Basic Auth"""
        credentials = f"{self.username}:{self.password}"
        encoded_credentials = base64.b64encode(credentials.encode()).decode()
        return f"Authorization: Basic {encoded_credentials}"
    
    def send_rtsp_command(self, command, headers, body=""):
        """Отправка RTSP команды и получение ответа"""
        request = f"{command} rtsp://{self.host}:{self.port}/ RTSP/1.0\r\n"
        request += f"CSeq: {self.cseq}\r\n"
        request += "\r\n".join(headers)
        if body:
            request += f"\r\nContent-Length: {len(body)}\r\n\r\n{body}"
        else:
            request += "\r\n"
        
        print(f"Отправка: {command}")
        self.rtsp_socket.send(request.encode())
        
        # Получение ответа
        response = b""
        while b"\r\n\r\n" not in response:
            chunk = self.rtsp_socket.recv(1024)
            if not chunk:
                break
            response += chunk
        
        self.cseq += 1
        return response.decode()
    
    def setup_rtp(self):
        """Настройка RTP сокета для приема аудиоданных"""
        self.rtp_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.rtp_socket.bind(('0.0.0.0', 0))  # Случайный свободный порт
        client_port = self.rtp_socket.getsockname()[1]
        return client_port
    
    def parse_rtp_packet(self, data):
        """
        Парсинг RTP пакета согласно RFC 3550
        RTP заголовок: 
         0                   1                   2                   3
         0 1 2 3 4 5 6 7 8 9 0 1 2 3 4 5 6 7 8 9 0 1 2 3 4 5 6 7 8 9 0 1
        +-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
        |V=2|P|X|  CC   |M|     PT      |       sequence number         |
        +-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
        |                           timestamp                           |
        +-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
        |           synchronization source (SSRC) identifier            |
        +-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
        """
        if len(data) < 12:
            return None, None
            
        # Парсим заголовок
        version_p_x_cc = data[0]
        payload_type = data[1] & 0x7F  # PT (7 bits)
        sequence_number = struct.unpack('>H', data[2:4])[0]
        timestamp = struct.unpack('>I', data[4:8])[0]
        ssrc = struct.unpack('>I', data[8:12])[0]
        
        # Проверяем тип полезной нагрузки
        if payload_type != self.payload_type:
            print(f"Предупреждение: неожиданный PT {payload_type}, ожидался {self.payload_type}")
        
        # Извлекаем аудиоданные (после 12-байтного заголовка)
        audio_data = data[12:]
        
        return audio_data, sequence_number
    
    def convert_audio_data(self, raw_data):
        """
        Конвертация сырых аудиоданных в правильный формат
        L16/24000/1 - 16-bit signed PCM, 24000 Hz, mono
        """
        try:
            # Преобразуем байты в массив 16-битных целых чисел
            # Используем big-endian так как RTP обычно использует сетевой порядок байтов
            audio_array = array.array('h')
            audio_array.frombytes(raw_data)
            
            # Конвертируем из big-endian в little-endian если нужно
            if audio_array.itemsize == 2:
                audio_array.byteswap()
            
            return audio_array.tobytes()
            
        except Exception as e:
            print(f"Ошибка конвертации аудио: {e}")
            return raw_data
    
    def receive_rtp_packets(self):
        """Поток для приема RTP пакетов"""
        print("Прием RTP пакетов...")
        packet_count = 0
        expected_sequence = None
        
        while self.recording:
            try:
                data, addr = self.rtp_socket.recvfrom(4096)
                packet_count += 1
                
                # Парсим RTP пакет
                audio_payload, sequence_number = self.parse_rtp_packet(data)
                
                if audio_payload:
                    # Проверяем последовательность пакетов
                    if expected_sequence is not None and sequence_number != expected_sequence:
                        lost_packets = sequence_number - expected_sequence
                        if lost_packets > 0:
                            print(f"Потеряно пакетов: {lost_packets}")
                    
                    expected_sequence = sequence_number + 1
                    
                    # Конвертируем аудиоданные
                    converted_audio = self.convert_audio_data(audio_payload)
                    self.audio_buffer.extend(converted_audio)
                    
                    # Вывод отладочной информации каждые 50 пакетов
                    if packet_count % 50 == 0:
                        print(f"Получено пакетов: {packet_count}, данных: {len(self.audio_buffer)} байт")
                        
            except socket.timeout:
                continue
            except Exception as e:
                if self.recording:
                    print(f"Ошибка при приеме RTP: {e}")
    
    def start_recording(self, duration=10, output_file="recorded_audio.wav"):
        """Основной метод для записи аудио"""
        try:
            # Инициализация RTSP соединения
            self.rtsp_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.rtsp_socket.connect((self.host, self.port))
            self.rtsp_socket.settimeout(10)
            
            print(f"Подключение к RTSP серверу {self.host}:{self.port}")
            
            # 1. Команда OPTIONS (первая попытка - без аутентификации)
            response = self.send_rtsp_command("OPTIONS", [
                "User-Agent: Python RTSP Client"
            ])
            print(f"OPTIONS ответ: {response.splitlines()[0]}")
            
            # Если требуется аутентификация, отправляем OPTIONS с авторизацией
            if "401 Unauthorized" in response:
                response = self.send_rtsp_command("OPTIONS", [
                    "User-Agent: Python RTSP Client",
                    self.get_auth_header()
                ])
                print(f"OPTIONS с аутентификацией: {response.splitlines()[0]}")
            
            # 2. Команда DESCRIBE
            response = self.send_rtsp_command("DESCRIBE", [
                "User-Agent: Python RTSP Client",
                self.get_auth_header(),
                "Accept: application/sdp"
            ])
            print(f"DESCRIBE ответ: {response.splitlines()[0]}")
            
            # Парсим SDP для получения параметров аудио
            if "200 OK" in response:
                sdp_start = response.find('v=0')
                if sdp_start != -1:
                    sdp_text = response[sdp_start:]
                    print("SDP параметры:")
                    for line in sdp_text.splitlines():
                        if line.startswith(('a=rtpmap:', 'm=audio')):
                            print(f"  {line}")
            
            # 3. Настройка RTP сокета
            client_port = self.setup_rtp()
            self.rtp_socket.settimeout(1)
            print(f"RTP клиентский порт: {client_port}")
            
            # 4. Команда SETUP
            response = self.send_rtsp_command("SETUP", [
                "User-Agent: Python RTSP Client",
                self.get_auth_header(),
                f"Transport: RTP/AVP;unicast;client_port={client_port}-{client_port + 1}"
            ])
            print(f"SETUP ответ: {response.splitlines()[0]}")
            
            # Извлекаем Session ID из ответа
            for line in response.splitlines():
                if line.startswith('Session:'):
                    self.session_id = line.split(';')[0].split(':')[1].strip()
                    print(f"Session ID: {self.session_id}")
                    break
            
            # 5. Команда PLAY (запускает передачу аудиоданных)
            response = self.send_rtsp_command("PLAY", [
                "User-Agent: Python RTSP Client",
                self.get_auth_header(),
                f"Session: {self.session_id}",
                "Range: npt=0.000-"
            ])
            print(f"PLAY ответ: {response.splitlines()[0]}")
            
            # Запускаем прием RTP пакетов в отдельном потоке
            self.recording = True
            rtp_thread = threading.Thread(target=self.receive_rtp_packets)
            rtp_thread.daemon = True
            rtp_thread.start()
            
            print(f"Запись аудио в течение {duration} секунд...")
            start_time = time.time()
            
            # Ожидание завершения записи
            while time.time() - start_time < duration:
                time.sleep(0.1)
                # Прогресс записи
                elapsed = time.time() - start_time
                if int(elapsed) % 5 == 0 and int(elapsed) > 0:
                    print(f"Записано {len(self.audio_buffer)} байт за {int(elapsed)} сек")
            
            # Останавливаем запись
            self.recording = False
            time.sleep(2)  # Даем время завершить прием последних пакетов
            
            # 6. Команда TEARDOWN
            if self.session_id:
                response = self.send_rtsp_command("TEARDOWN", [
                    "User-Agent: Python RTSP Client",
                    self.get_auth_header(),
                    f"Session: {self.session_id}"
                ])
                print(f"TEARDOWN ответ: {response.splitlines()[0]}")
            
            # Сохраняем в WAV файл
            self.save_to_wav(output_file)
            print(f"Аудио сохранено в {output_file}")
            print(f"Общий размер данных: {len(self.audio_buffer)} байт")
            
            # Проверяем ожидаемый размер
            expected_size = duration * self.sample_rate * self.sample_width * self.channels
            print(f"Ожидаемый размер: {expected_size} байт")
            if len(self.audio_buffer) > expected_size:
                print(f"Предупреждение: получено больше данных чем ожидалось")
            
        except Exception as e:
            print(f"Ошибка: {e}")
        finally:
            self.cleanup()
    
    def save_to_wav(self, filename):
        """Сохранение аудиоданных в WAV файл"""
        try:
            with wave.open(filename, 'wb') as wav_file:
                wav_file.setnchannels(self.channels)
                wav_file.setsampwidth(self.sample_width)
                wav_file.setframerate(self.sample_rate)
                wav_file.writeframes(bytes(self.audio_buffer))
            print("WAV файл успешно создан")
        except Exception as e:
            print(f"Ошибка сохранения WAV: {e}")
    
    def cleanup(self):
        """Очистка ресурсов"""
        self.recording = False
        if self.rtsp_socket:
            self.rtsp_socket.close()
        if self.rtp_socket:
            self.rtp_socket.close()
        print("Ресурсы освобождены")

# Использование программы
if __name__ == "__main__":
    # Настройки из вашего устройства
    HOST = "192.168.1.197"
    USERNAME = "igsound"
    PASSWORD = "igsound"
    
    recorder = RTSPAudioRecorder(HOST, username=USERNAME, password=PASSWORD)
    recorder.start_recording(duration=10, output_file="recorded_audio.wav")