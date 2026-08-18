FROM ubuntu:latest

# تحديث وتثبيت الأدوات الأساسية وخادم SSH
RUN apt-get update && apt-get install -y openssh-server sudo

# إنشاء المستخدم وتحديد كلمة المرور (قم بتغيير qwedsa***qweQWE لكلمة المرور التي تريدها)
RUN useradd -rm -d /home/daytona -s /bin/bash -g root -G sudo -u 1000 daytona
RUN echo 'daytona:qwedsa***qweQWE' | chpasswd

# السماح للاتصال عبر SSH
RUN mkdir /var/run/sshd
EXPOSE 22

CMD ["/usr/sbin/sshd", "-D"]

