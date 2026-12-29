# Manage Orders App

A serverless order management system for small businesses, built on AWS.

Business owners sign up, record the orders they receive from their customers, and manage them from a web application. Each business can access only its own orders.

> **Status:** in development. This is the final project of an AWS cloud course, and the features below describe the planned system.

## Features

- **Accounts** – sign up, sign in and sign out with an email address
- **Order management** – create, view, update and delete orders, sorted by creation date
- **Email notifications** – optional alerts when an order is deleted
- **Automatic backup** – every deleted order is saved as a text file for 30 days
- **PDF reports** – a downloadable summary of the business's deleted orders
- **Import from a file** – upload a CSV file and add many orders at once

## Architecture

```mermaid
flowchart LR
    User([Business owner]) --> Web[Web app<br/>GitHub Pages]
    Web -->|sign in| Cognito[Amazon Cognito]
    Web -->|HTTPS + ID token| API[Amazon API Gateway]
    API -.->|verify token| Cognito
    API --> Orders[Lambda<br/>orders]
    API --> Notifications[Lambda<br/>notifications]
    API --> Report[Lambda<br/>PDF report]
    API --> Import[Lambda<br/>import orders]
    Orders --> DB[(Amazon DynamoDB)]
    DB -->|stream: order deleted| Notify[Lambda<br/>notify]
    DB -->|stream: order deleted| Backup[Lambda<br/>backup]
    Notifications --> SNS[Amazon SNS]
    Notify --> SNS
    SNS -->|email| User
    Backup --> S3[(Amazon S3)]
    Report <--> S3
    Import --> Queue[Amazon SQS]
    Queue --> Worker[Lambda<br/>import worker]
    Worker --> DB
```

Deleting an order returns a response right away. The notification and the backup then run separately in the background, so neither one delays the user or the other.

## Technologies

| Area | Technology |
|---|---|
| Frontend | HTML, CSS, JavaScript, GitHub Pages |
| Authentication | Amazon Cognito |
| API | Amazon API Gateway (REST) |
| Backend | AWS Lambda, Python 3.12 |
| Database | Amazon DynamoDB and DynamoDB Streams |
| File storage | Amazon S3 |
| Notifications | Amazon SNS |
| Order import | Amazon SQS |

## Security

- API operations require a signed-in user.
- The business is identified from the verified sign-in token, never from data sent by the client.
- Order ownership is checked in the backend on every request.
- Files are stored in a private bucket, and reports are shared through temporary links.

## Repository structure

| Folder | Content |
|---|---|
| [`auth-orders/`](auth-orders/) | Authentication and order management |
| [`delete-flow/`](delete-flow/) | Notifications, backup and PDF reports |
| [`frontend/`](frontend/) | Web application |
| [`extension/`](extension/) | Importing orders from a file |
| [`docs/`](docs/) | Diagrams, screenshots and documentation |

Names, data formats and API definitions are in the [team guidelines](GUIDELINES.md).
