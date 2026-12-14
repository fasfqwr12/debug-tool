#ifndef SERIALPORTIP_H
#define SERIALPORTIP_H

#include <QWidget>

namespace Ui {
class SerialPortIP;
}

class SerialPortIP : public QWidget
{
    Q_OBJECT

public:
    explicit SerialPortIP(QWidget *parent = nullptr);
    ~SerialPortIP();

public:
    void ReadIp();
    void GetIp();

private slots:
    void on_pushButton_clicked();

signals:
    void sigTransferIp(QList<QString>);
    void sigTransferPost(QList<QString>);

private:
    Ui::SerialPortIP *ui;
};

#endif // SERIALPORTIP_H
